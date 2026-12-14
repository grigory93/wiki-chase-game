# Spec: Google Cloud CI/CD Pipeline, Operational Tooling & Production Deployment — V1

**Iteration:** `003-gcp-cicd-deploy`  
**Status:** approved (in implementation)  
**Base Specs:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md), [002-v2-focused-ui-ux/SPEC.md](../002-v2-focused-ui-ux/SPEC.md)  
**Branch:** `feat/gcp-ship-deploy`

---

## 1. Objective

Establish a production-grade, repeatable, secure **Google Cloud Platform (GCP) CI/CD pipeline**, operational processes, scripts, observability, and Infrastructure as Code (IaC) templates for **Wiki Chase**, and deploy live **Staging** and **Production** services to **Google Cloud Run** (`wiki-2-teams-game`, `us-central1`).

### Core Goals
1. **Verified Cloud Build Supply Chain (`cloudbuild.yaml`):** Run lint (`ruff`), formatting check, unit/integration tests (`pytest`), dependency audit (`pip-audit`), secret scan, and multi-stage container build inside Cloud Build using a dedicated least-privilege builder service account (`CLOUD_LOGGING_ONLY` + `requestedVerifyOption: VERIFIED` SLSA provenance), pushing tagged artifacts to regional **Artifact Registry** with lifecycle cleanup policies.
2. **Immutable Digest Promotion & Binary Authorization (`prod`):** Separate image build from deployment so Cloud Build mints the `built-by-cloud-build` attestation before promotion. Export an **SPDX 2.3 SBOM** (`gcloud artifacts sbom export`), deploy the exact `@sha256:<HEX>` digest to **Staging** (unblocked) for automated smoke verification, and promote that exact verified `@sha256:<HEX>` digest to **Production** with **Binary Authorization** active enforcement (`ENFORCED_BLOCK_AND_AUDIT_LOG`, `--binary-authorization=default`).
3. **Keyless GitHub Actions CI/CD via Workload Identity Federation (WIF):** Zero static JSON service account keys. Authenticate GitHub Actions (`grigory93/wiki-chase-game`) to GCP via OIDC Workload Identity Federation scoped strictly to `assertion.repository == 'grigory93/wiki-chase-game'`, automating PR verification (`ci.yml`) and Staging → Production delivery (`cd.yml`).
4. **Idempotent Operational Scripts & Instant Rollback:** Provide clean, modular, shell-safe scripts under `scripts/gcp/` (and an upgraded root `deploy.sh`) covering GCP bootstrap, verified build + SBOM export, environment deployment, post-deploy HTTP + WebSocket smoke testing, Binary Authorization setup, and zero-downtime revision rollback.
5. **Production Observability, Launch Readiness & IaC:** Configure live Cloud Monitoring uptime checks and high-signal Cloud Run PromQL alert policies (availability SLO burn rate, P95 latency, memory/CPU saturation, instance ceiling saturation, 4xx spikes), provide production-ready Terraform HCL templates under `infra/terraform/` (aligned with `google-cicd-terraform` and `cloud-run-alert-configuration`), and document the Shipping & Launch runbook, rollback playbook, error budget policy, and ADR.

---

## 2. Tech Stack & Target Cloud Architecture

- **Application Runtime:** Python 3.12 (`uv`), FastAPI + Uvicorn + Jinja2 + WebSockets (`src/wiki_chase/main.py`)
- **Containerization:** Multi-stage non-root `Dockerfile` (`python:3.12-slim`, UID `10001`, read-only `.venv`, port `8080`, `--workers 1`)
- **GCP Project & Region:** `wiki-2-teams-game` (Project Number `68475415985`), `us-central1`
- **Container Registry:** Artifact Registry Docker repository `us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase` (with automated cleanup policy)
- **Build & Provenance:** Cloud Build (`cloudbuild.yaml`, `requestedVerifyOption: VERIFIED`, `CLOUD_LOGGING_ONLY`) + Artifact Analysis SPDX 2.3 SBOM + Binary Authorization (`ENFORCED_BLOCK_AND_AUDIT_LOG`, `built-by-cloud-build` attestor)
- **Compute Targets (Public Unauthenticated Web App):**
  - Staging: `wiki-chase-game-staging` (no BinAuthz, `--max-instances=1`, `--min-instances=0`, `--concurrency=100`, `--timeout=3600`, `1 vCPU`, `512Mi`)
  - Production: `wiki-chase-game` (`--binary-authorization=default`, `--max-instances=1`, `--min-instances=0`, `--concurrency=100`, `--timeout=3600`, `1 vCPU`, `512Mi`)
- **Dedicated Least-Privilege Identities (Zero Default Compute SA, Zero JSON Keys):**
  - Runtime SA: `wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com` (zero project-level roles)
  - Builder SA: `wiki-chase-builder@wiki-2-teams-game.iam.gserviceaccount.com` (`artifactregistry.writer`, `logging.logWriter`, `serviceusage.serviceUsageConsumer`, scoped GCS source bucket object viewer)
  - Deployer SA: `wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com` (GitHub WIF principal: `cloudbuild.builds.editor`, `run.admin`, `artifactregistry.reader`, `logging.viewer`, `serviceusage.serviceUsageConsumer`, `storage.objectAdmin` on Cloud Build staging bucket, `iam.serviceAccountUser` scoped to runtime & builder SAs only)
- **Wikimedia User-Agent:** `WikiChase/0.1 (https://github.com/grigory93/wiki-chase-game)`

---

## 3. Commands

```bash
# Local quality checks
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/pytest -v
.venv/bin/pip-audit --skip-editable

# Shell syntax & safety validation
bash -n deploy.sh scripts/gcp/*.sh

# GCP bootstrap (idempotent APIs, AR repo, SAs, IAM, WIF, staging bucket, monitoring)
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/bootstrap.sh

# Verified Cloud Build + immutable digest resolution + SPDX 2.3 SBOM export
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/build.sh

# Configure Binary Authorization production policy (after first verified Cloud Build)
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/setup-binauthz.sh

# Deploy immutable digest to staging or prod
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
  ./scripts/gcp/deploy-env.sh --env staging --image <IMAGE_URI@sha256:...>

GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
  ./scripts/gcp/deploy-env.sh --env prod --image <IMAGE_URI@sha256:...>

# Live HTTP + Security Header + API + WebSocket smoke verification
./scripts/gcp/smoke-test.sh https://<SERVICE_URL>

# Instant revision rollback
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
  ./scripts/gcp/rollback.sh --env prod --revision <REVISION_NAME>
```

---

## 4. Project Structure

```text
.gcloudignore                                   # Cloud Build upload exclusions (keeps tests/ for CI, excludes secrets/.git/.venv)
cloudbuild.yaml                                 # Verified Cloud Build CI + container build pipeline (SLSA provenance)
deploy.sh                                       # Top-level wrapper delegating to modular scripts/gcp/*
.github/workflows/
├── ci.yml                                      # Fast PR & push CI (ruff, pytest, pip-audit, secret scan, docker build)
└── cd.yml                                      # Keyless WIF CD (verified Cloud Build → SBOM → Staging + smoke → Prod BinAuthz + smoke)
scripts/gcp/
├── common.sh                                   # Shared validation, secret scanning, digest checks, logging helpers
├── bootstrap.sh                                # Idempotent GCP project bootstrap (APIs, AR, SAs, IAM, WIF, bucket, monitoring)
├── build.sh                                    # Secret scan + Cloud Build submit + digest capture + SPDX SBOM export
├── setup-binauthz.sh                           # Binary Authorization policy backup & import
├── deploy-env.sh                               # Immutable-digest Cloud Run deploy (staging or BinAuthz-enforced prod)
├── smoke-test.sh                               # End-to-end HTTP, security header, REST API, and live WebSocket verification
└── rollback.sh                                 # Instant Cloud Run traffic rollback + post-rollback health verification
infra/
├── gcp/
│   ├── binauthz-policy.yaml                    # Production Binary Authorization policy (ENFORCED_BLOCK_AND_AUDIT_LOG)
│   ├── ar-cleanup-policy.json                  # Artifact Registry retention policy (FinOps)
│   └── monitoring/
│       └── alert-policies.json                 # Cloud Monitoring PromQL alert definitions for direct gcloud provisioning
└── terraform/
    ├── versions.tf                             # Terraform >= 1.6.0, hashicorp/google >= 7.20.0, GCS backend config
    ├── variables.tf                            # Typed variables with explicit defaults & descriptions
    ├── main.tf                                 # APIs, Artifact Registry, SAs, IAM, WIF, Cloud Run v2, Binary Authorization
    ├── monitoring.tf                           # Cloud Run PromQL alerting suite (cloud-run-alert-configuration standard)
    ├── outputs.tf                              # Service URLs, AR repo, WIF provider, SA emails
    └── README.md                               # Init/validate/plan/apply instructions
docs/
├── adr/001-gcp-cicd-cloud-run-architecture.md  # Architectural Decision Record
├── runbooks/gcp-deployment-and-operations.md   # Shipping checklist, rollout thresholds, error budgets, monitoring, rollback, teardown
└── spec/003-gcp-cicd-deploy/                   # SPEC.md, plan.md, tasks.md
```

---

## 5. Code Style & Conventions

- **Bash Scripts:** `#!/usr/bin/env bash`, `set -euo pipefail`, double-quoted variable expansions, explicit `--project` / `--region` / `--quiet` flags on every `gcloud` call, no attribution headers inside committed repo scripts, idempotent describe-before-create checks, clear error messages to `stderr`.
- **YAML & Terraform:** 2-space indentation, explicit pinned action versions in GitHub Actions (`@v4`, `@v2`), lowercase Terraform variable types (`string`, `number`, `map(...)`), `"main"` singleton resource naming, `google_project_iam_member` (never authoritative `google_project_iam_policy`), mandatory `created-with-google-skill = "cloud-run-alert-configuration"` labels on Terraform alert policies.
- **Example Script Pattern:**
  ```bash
  ensure_service_account() {
    local sa_name="$1"
    local display_name="$2"
    local sa_email="${sa_name}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
    if ! gcloud iam service-accounts describe "${sa_email}" --project="${GCP_PROJECT_ID}" --quiet >/dev/null 2>&1; then
      gcloud iam service-accounts create "${sa_name}" \
        --display-name="${display_name}" \
        --project="${GCP_PROJECT_ID}" \
        --quiet
    fi
  }
  ```

---

## 6. Testing & Verification Strategy

1. **Static & Unit Checks:** `ruff check`, `ruff format --check`, `pytest` (all existing 48+ tests remain green), `pip-audit`, `bash -n` on all shell scripts, Python YAML syntax validation on `cloudbuild.yaml`, `.github/workflows/*.yml`, and `infra/gcp/binauthz-policy.yaml`, JSON validation on `ar-cleanup-policy.json` and monitoring policies.
2. **Security Pre-Flight:** Automated secret scan runs before every build/deploy and in CI/CD; zero service account JSON keys created or committed; least-privilege IAM verified.
3. **Live Cloud Verification:**
   - Verified Cloud Build completes with `SUCCESS` and produces SLSA provenance + `built-by-cloud-build` attestation.
   - SPDX 2.3 SBOM exported to Artifact Registry for the exact `@sha256:<HEX>` digest.
   - Staging (`wiki-chase-game-staging`) deploys cleanly and passes full `smoke-test.sh` (HTTP `/healthz`, `/`, CSP/HSTS/security headers, static immutable cache headers, `POST /api/rooms`, `/api/wiki/search`, live WebSocket room join & state sync).
   - Binary Authorization policy imported in `ENFORCED_BLOCK_AND_AUDIT_LOG` mode.
   - Production (`wiki-chase-game`) deploys the verified `@sha256:<HEX>` digest with `--binary-authorization=default`, passes full `smoke-test.sh`, and is verified live with zero error logs.
   - Cloud Monitoring uptime check & PromQL alert policies are active in `wiki-2-teams-game`.
   - GitHub Actions repository variables are configured and `feat/gcp-ship-deploy` is pushed with green CI.

---

## 7. Boundaries

- **Always do:**
  - Validate every `gcloud` leaf command syntax with `gcloud help` before first use; include `--project`, `--region`/`--location`, `--quiet`, and data-reduction flags on list commands.
  - Deploy Cloud Run by immutable `@sha256:<HEX>` image digest and use dedicated least-privilege service accounts.
  - Keep `--max-instances=1`, `--min-instances=0`, `--timeout=3600`, `--concurrency=100` for V1 single-instance in-memory WebSocket correctness.
  - Leave unrelated uncommitted files (`docs/BACKLOG.md`, `docs/TOOLS.md`) untouched and uncommitted.
- **Ask first:**
  - Deleting any GCP resource (`gcloud * delete`), altering billing accounts, modifying org-level policies, or weakening/disabling Binary Authorization after enablement.
- **Never do:**
  - Commit secrets, `.env` files, or service account JSON keys.
  - Use the default Compute Engine service account for Cloud Build or Cloud Run.
  - Use `google_project_iam_policy` in Terraform or put `CLOUDSDK_METRICS_REQUEST_ATTRIBUTION` inside committed scripts/Terraform.

---

## 8. Success Criteria

- [ ] `docs/spec/003-gcp-cicd-deploy/{SPEC.md,plan.md,tasks.md}` and `docs/spec/README.md` committed on `feat/gcp-ship-deploy`.
- [ ] `cloudbuild.yaml`, `.gcloudignore`, `scripts/gcp/*.sh`, updated `deploy.sh`, `.github/workflows/ci.yml`, `.github/workflows/cd.yml`, `infra/gcp/*`, `infra/terraform/*`, ADR, runbook, and updated `README.md` all pass syntax/lint/test checks.
- [ ] GCP project `wiki-2-teams-game` bootstrapped with required APIs, Artifact Registry + cleanup policy, 3 dedicated least-privilege SAs, GitHub WIF pool/provider, Cloud Build source bucket, and Cloud Monitoring uptime check + alert policies.
- [ ] Verified Cloud Build builds and pushes container image with SLSA provenance (`VERIFIED`) and exports SPDX 2.3 SBOM.
- [ ] Staging Cloud Run service (`wiki-chase-game-staging`) live and passing full HTTP + WebSocket smoke test.
- [ ] Binary Authorization policy active (`ENFORCED_BLOCK_AND_AUDIT_LOG`) requiring `built-by-cloud-build` attestation.
- [ ] Production Cloud Run service (`wiki-chase-game`) live with `--binary-authorization=default` on immutable `@sha256:<HEX>` digest and passing full HTTP + WebSocket smoke test + verified Cloud Logging.
- [ ] GitHub Actions variables configured via `gh` CLI, `feat/gcp-ship-deploy` pushed to `origin`, and all local tests pass with clean commits.

---

## 9. Out of Scope (Deferred)

- **Custom domain / Cloud Load Balancer / Cloud Armor WAF:** Deferred to V2; Cloud Run managed `*.run.app` TLS endpoints with built-in HSTS and app-level rate limiting cover V1 launch.
- **Multi-instance Redis / Memorystore state:** Deferred per `docs/BACKLOG.md` §6; V1 deliberately runs `--max-instances=1`.
- **Cloud Deploy multi-target delivery pipeline:** Deferred; GitHub Actions keyless WIF + Cloud Build + immutable-digest Staging → Production promotion provides full traceability and BinAuthz enforcement with simpler operational overhead for V1.
- **Notification channel paging (PagerDuty/Slack/Email):** Alert policies are created and active in Cloud Monitoring; attaching specific external notification channel IDs is parameterized (`notification_channels` / `GCP_ALERT_CHANNELS`) for user customization post-launch.
