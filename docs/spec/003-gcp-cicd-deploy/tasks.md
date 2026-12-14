# Tasks: Google Cloud CI/CD Pipeline, Operational Tooling & Production Deployment

**Plan:** [docs/spec/003-gcp-cicd-deploy/plan.md](./plan.md)  
**Spec:** [docs/spec/003-gcp-cicd-deploy/SPEC.md](./SPEC.md)

---

## Phase 1: Specification & Build Supply-Chain Foundation

### Task 1: Commit Specification, Plan, and Task Breakdown
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `docs/spec/003-gcp-cicd-deploy/{SPEC.md,plan.md,tasks.md}` created and aligned with `spec-driven-development`, `google-cicd-pipeline-design`, `google-cicd-deploy`, and `shipping-and-launch`.
  - [x] `docs/spec/README.md` lists iteration `003-gcp-cicd-deploy`.
- **Verification:** Files readable and committed atomically on `feat/gcp-ship-deploy`.
- **Files:** `docs/spec/003-gcp-cicd-deploy/{SPEC.md,plan.md,tasks.md}`, `docs/spec/README.md`

### Task 2: Add `.gcloudignore`, `cloudbuild.yaml`, and GCP Policy Configs
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `.gcloudignore` excludes `.git/`, `.venv/`, `.agents/`, `.env*`, caches, and local artifacts while preserving `Dockerfile`, `src/`, `tests/`, `pyproject.toml`, `uv.lock`, `README.md`.
  - [x] `cloudbuild.yaml` runs lint (`ruff`), format check, `pytest`, `pip-audit`, builds multi-stage image, pushes to Artifact Registry under top-level `images:`, and sets `options.logging: CLOUD_LOGGING_ONLY` + `options.requestedVerifyOption: VERIFIED`.
  - [x] `infra/gcp/binauthz-policy.yaml`, `infra/gcp/ar-cleanup-policy.json`, and `infra/gcp/monitoring/` alert definitions are valid YAML/JSON following GCP best practices.
- **Verification:** YAML/JSON parse validation + existing `pytest` & `ruff` green + atomic commit.
- **Files:** `.gcloudignore`, `cloudbuild.yaml`, `infra/gcp/binauthz-policy.yaml`, `infra/gcp/ar-cleanup-policy.json`, `infra/gcp/monitoring/alert-policies.json`

### Checkpoint 1 (After Tasks 1–2)
- [x] All YAML/JSON configs validate cleanly.
- [x] Local `ruff` and `pytest` pass (48/48).

---

## Phase 2: Modular Idempotent GCP Scripts

### Task 3: Validate `gcloud` Leaf Commands & Implement `scripts/gcp/` Operational Scripts
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] Leaf `gcloud help` syntax verified for all `gcloud` commands used in scripts.
  - [x] `scripts/gcp/common.sh`, `bootstrap.sh`, `build.sh`, `setup-binauthz.sh`, `deploy-env.sh`, `smoke-test.sh`, `rollback.sh` created with `set -euo pipefail`, idempotency, secret scanning, immutable digest validation, and zero hardcoded secrets or attribution headers.
  - [x] Root `deploy.sh` upgraded to orchestrate the verified pipeline while preserving `--rollback` compatibility.
- **Verification:** `bash -n deploy.sh scripts/gcp/*.sh`, executable bits set, smoke-test unit check against local FastAPI app or dry validation, atomic commit.
- **Files:** `scripts/gcp/*.sh`, `deploy.sh`

### Checkpoint 2 (After Task 3)
- [x] All scripts pass `bash -n` and executable checks.
- [x] Secret scan passes cleanly.

---

## Phase 3: GitHub Actions CD, Terraform IaC & Launch Documentation

### Task 4: Upgrade `.github/workflows/ci.yml` and Add Keyless WIF `.github/workflows/cd.yml`
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `ci.yml` includes secret scanning and shell syntax checks alongside ruff, pytest, pip-audit, and Docker build.
  - [x] `cd.yml` authenticates via `google-github-actions/auth@v2` using keyless WIF (`id-token: write`), runs verified Cloud Build + SPDX SBOM export, deploys to Staging + runs `smoke-test.sh`, then promotes the identical immutable `@sha256` digest to Production with `--binary-authorization=default` + runs `smoke-test.sh`.
- **Verification:** YAML syntax validation, zero hardcoded credentials, atomic commit.
- **Files:** `.github/workflows/ci.yml`, `.github/workflows/cd.yml`

### Task 5: Author Production Terraform IaC Templates & Cloud Run PromQL Alerting Suite
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `infra/terraform/{versions.tf,variables.tf,main.tf,monitoring.tf,outputs.tf,README.md}` follows `google-cicd-terraform` (Google provider `>= 7.20.0`, GCS backend, `google_project_iam_member`, no default Compute SA, no JSON keys) and `cloud-run-alert-configuration` (PromQL SLO burn rate, latency, saturation, FinOps, mandatory `created-with-google-skill = "cloud-run-alert-configuration"` labels, omitted `duration` for lookbacks >25h).
- **Verification:** HCL structural & syntax verification, atomic commit.
- **Files:** `infra/terraform/*`

### Task 6: Write Shipping & Launch Runbook, ADR, and Update `README.md`
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `docs/adr/001-gcp-cicd-cloud-run-architecture.md` documents architectural decisions and trade-offs.
  - [x] `docs/runbooks/gcp-deployment-and-operations.md` includes Pre-Launch Checklist, Staged Rollout Thresholds, Error Budget Release Gate, Monitoring/Logging LQL & PromQL queries, Binary Authorization troubleshooting, Rollback Playbook, and Teardown Guide.
  - [x] `README.md` updated with accurate GCP CI/CD, deploy, smoke-test, and rollback instructions.
- **Verification:** Markdown link check, atomic commit.
- **Files:** `docs/adr/001-gcp-cicd-cloud-run-architecture.md`, `docs/runbooks/gcp-deployment-and-operations.md`, `README.md`

### Checkpoint 3 (After Tasks 4–6)
- [x] All local checks (`ruff`, `pytest`, `bash -n`, YAML/JSON validation, secret scan) pass with zero errors.

---

## Phase 4: Live GCP Provisioning, Deployment & End-to-End Verification

### Task 7: Bootstrap GCP Project `wiki-2-teams-game` (`us-central1`)
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] Required GCP APIs enabled.
  - [x] Artifact Registry Docker repo `wiki-chase` created with cleanup policy applied.
  - [x] Dedicated Cloud Build source GCS bucket (`wiki-2-teams-game-cb-source`) created with uniform bucket-level access, public access prevention, and 7-day lifecycle cleanup.
  - [x] Dedicated SAs (`wiki-chase-runtime`, `wiki-chase-builder`, `wiki-chase-deployer`) created with least-privilege IAM bindings.
  - [x] GitHub Actions OIDC Workload Identity Pool & Provider created and bound to `grigory93/wiki-chase-game`.
  - [x] Cloud Monitoring uptime check & alert policies provisioned.
- **Verification:** Idempotent re-check of created GCP resources via `gcloud` describe/list commands.

### Task 8: Run Verified Cloud Build, Export SPDX SBOM, Deploy Staging & Smoke Test
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] Verified Cloud Build succeeds (`requestedVerifyOption: VERIFIED`), pushing image to Artifact Registry and minting `built-by-cloud-build` attestation.
  - [x] Immutable `@sha256:<HEX>` digest captured and SPDX 2.3 SBOM exported via `gcloud artifacts sbom export`.
  - [x] Staging Cloud Run service (`wiki-chase-game-staging`) deployed by immutable digest using `wiki-chase-runtime` SA and passes `scripts/gcp/smoke-test.sh` (HTTP + security headers + REST API + live WebSocket).
- **Verification:** `scripts/gcp/smoke-test.sh` exits 0 against live staging URL.

### Task 9: Enable Production Binary Authorization, Deploy Prod & Verify Live
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `projects/wiki-2-teams-game/attestors/built-by-cloud-build` verified to exist.
  - [x] Binary Authorization policy imported in `ENFORCED_BLOCK_AND_AUDIT_LOG` mode.
  - [x] Production Cloud Run service (`wiki-chase-game`) deployed with `--binary-authorization=default` using the exact verified `@sha256:<HEX>` digest and `wiki-chase-runtime` SA.
  - [x] `scripts/gcp/smoke-test.sh` exits 0 against live production URL.
  - [x] Cloud Logging inspected — zero application crashes or 5xx errors; Cloud Monitoring uptime check targeting live production URL is active.
- **Verification:** Live `smoke-test.sh`, `gcloud run services describe`, `gcloud container binauthz policy export`, `gcloud logging read`.

### Task 10: Configure GitHub Actions Variables, Push Branch & Final Audit
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] GitHub Actions repository variables (`GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WIF_PROVIDER`, `GCP_DEPLOY_SA`, `GCP_AR_REPO`, `WIKI_CHASE_WIKI_USER_AGENT`) set via `gh variable set`.
  - [x] Branch `feat/gcp-ship-deploy` pushed to `origin` (leaving `docs/BACKLOG.md` and `docs/TOOLS.md` untouched).
  - [x] All tasks in `tasks.md` checked off and `docs/spec/003-gcp-cicd-deploy/SPEC.md` marked `Status: implemented`.
- **Verification:** `gh variable list`, `git status -sb`, `git log -n 8 --oneline`, all tests green.
