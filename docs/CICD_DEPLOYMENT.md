# CI/CD Pipeline & Application Deployment Guide

**Target GCP Project:** `wiki-2-teams-game` (`us-central1`)  
**Source Repository:** `grigory93/wiki-chase-game`  
**Companion Architecture Doc:** [`docs/CLOUD_DESIGN.md`](./CLOUD_DESIGN.md)  
**Operations & SRE Runbook:** [`docs/runbooks/gcp-deployment-and-operations.md`](./runbooks/gcp-deployment-and-operations.md)

---

## Part 1: CI/CD & Deployment Overview (Quick Understanding)

### How Code Ships to Production

Every change moves through **four automated, gated stages** with zero static cloud credentials and byte-for-byte artifact parity between Staging and Production:

1. **Continuous Integration (`ci.yml`):** Runs on every PR and branch push (`main`, `feat/**`) to validate secret hygiene, shell syntax, Python lint/format (`ruff`), unit/integration tests (`pytest`), dependency CVEs (`pip-audit`), GCP policy YAML/JSON, and Docker buildability.
2. **Verified Build & Attestation (`cd.yml` → `scripts/gcp/build.sh` → `cloudbuild.yaml`):** Triggered on merge to `main`, `v*` tags, or manual `workflow_dispatch`. Authenticates to GCP via keyless **OIDC Workload Identity Federation (WIF)**, runs a verified remote **Cloud Build** (`SLSA Build Level 3`), pushes an immutable `@sha256` container image to **Artifact Registry**, auto-mints the `built-by-cloud-build` **Binary Authorization** attestation, and exports an **SPDX 2.3 SBOM**.
3. **Staging Deployment & Smoke Verification (`deploy-staging`):** Deploys the immutable `@sha256` digest to `wiki-chase-game-staging` (Binary Authorization exempt) and executes automated end-to-end HTTP, security-header, REST API, and live WebSocket smoke tests (`scripts/gcp/smoke-test.sh`).
4. **Production Promotion & Verification (`deploy-prod`):** Promotes the **exact same `@sha256` digest** to `wiki-chase-game` with `--binary-authorization=default` enforced (`ENFORCED_BLOCK_AND_AUDIT_LOG`), then re-runs the full smoke test suite.

### End-to-End Pipeline Flow

```mermaid
flowchart LR
    subgraph CI["1. Continuous Integration (ci.yml)"]
        PR["PR / Push (main, feat/**)"]
        LintTest["Secret Scan, bash -n, ruff, pytest, pip-audit"]
        DockerCI["Validate GCP Configs & docker build"]
        PR --> LintTest --> DockerCI
    end

    subgraph Build["2. Verified Build & Attest (cd.yml)"]
        Trigger["Push main / Tag v* / Manual Dispatch"]
        WIF["Keyless OIDC WIF Auth (wiki-chase-deployer)"]
        CB["Cloud Build (cloudbuild.yaml, SLSA L3 VERIFIED)"]
        AR["Artifact Registry (@sha256 digest) + SPDX SBOM"]
        Trigger --> WIF --> CB --> AR
    end

    subgraph Staging["3. Staging Gate"]
        DepStg["Deploy wiki-chase-game-staging (BinAuthz Exempt)"]
        SmokeStg["smoke-test.sh (HTTP, Headers, API, Live WSS)"]
        AR --> DepStg --> SmokeStg
    end

    subgraph Prod["4. Production Release"]
        BinAuthz["Binary Authorization Gate (built-by-cloud-build)"]
        DepProd["Deploy wiki-chase-game (--binary-authorization=default)"]
        SmokeProd["smoke-test.sh (HTTP, Headers, API, Live WSS)"]
        SmokeStg --> BinAuthz --> DepProd --> SmokeProd
    end
```

### Live Endpoints & Promotion Invariants

| Environment | Cloud Run Service | Live URL | Binary Authorization | Promotion Rule |
| :--- | :--- | :--- | :--- | :--- |
| **Staging** | `wiki-chase-game-staging` | `https://wiki-chase-game-staging-mpjw2pogiq-uc.a.run.app` | Exempt (`--clear-binary-authorization`) | Must pass `smoke-test.sh` before Prod runs |
| **Production** | `wiki-chase-game` | `https://wiki-chase-game-mpjw2pogiq-uc.a.run.app` | Enforced (`--binary-authorization=default`) | Only promotes the exact `@sha256` digest verified in Staging |

---

## Part 2: Pipeline Stages & Deployment Deep Dives

### 1. Continuous Integration (`.github/workflows/ci.yml`)

**Triggers:** Pull requests targeting `main`; pushes to `main` and `feat/**`.  
**Permissions:** Minimal read-only (`contents: read`).

| Job | Step | Command / Check | Failure Impact |
| :--- | :--- | :--- | :--- |
| `lint-and-test` | Secret scan & shell syntax | `bash -n deploy.sh scripts/gcp/*.sh` and `scan_for_secrets` | Blocks merge on syntax errors or leaked secrets/keys |
| `lint-and-test` | Dependency sync | `uv sync --frozen` (Python 3.12) | Enforces deterministic lockfile (`uv.lock`) |
| `lint-and-test` | Lint & formatting | `uv run ruff check src tests` & `uv run ruff format --check src tests` | Enforces code style and security lint rules (`S`) |
| `lint-and-test` | Test suite | `uv run pytest -v` | Validates all unit and integration tests |
| `lint-and-test` | Dependency CVE audit | `uv run pip-audit --skip-editable` | Flags vulnerable Python dependencies |
| `docker-build` | GCP & CI/CD config validation | Python YAML/JSON parse of `cloudbuild.yaml`, `binauthz-policy.yaml`, `dependabot.yml`, `ci.yml`, `cd.yml`, `ar-cleanup-policy.json`, `alert-policies.json` | Prevents broken pipeline/policy configs |
| `docker-build` | Container build test | `docker build --tag wiki-chase-game:ci .` | Verifies multi-stage `Dockerfile` builds cleanly |

---

### 2. Continuous Delivery (`.github/workflows/cd.yml`)

**Triggers:**
- Push to `main` (automated Staging → Production rollout)
- Push of version tag `v*` (tagged release)
- Manual `workflow_dispatch` with input `target`:
  - `staging` — build, deploy Staging, and smoke test only
  - `staging-and-prod` — full Staging → Production promotion

**Concurrency & Supply-Chain Safety:**
- All third-party GitHub Actions in `ci.yml` and `cd.yml` are pinned to verified 40-character Git commit SHAs and tracked weekly via [`.github/dependabot.yml`](../.github/dependabot.yml).
- `concurrency.group: gcp-cd-deploy` with `cancel-in-progress: false` serializes deployments across `main` pushes, `v*` tags, and `workflow_dispatch` runs so two deploys never race on Cloud Run traffic updates.
- `permissions: { contents: read, id-token: write }` enables short-lived OIDC tokens for `google-github-actions/auth` (verified against repository, `refs/heads/main` / `refs/tags/v*`, and `.github/workflows/cd.yml` in the GCP WIF CEL condition) with zero static credentials.
- `deploy-prod` runs under GitHub Environment `production`, supporting optional environment protection rules and manual reviewer gates.

#### Job Breakdown
1. **`build-and-attest`:**
   - Authenticates via WIF as `wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com`.
   - Runs `./scripts/gcp/build.sh --tag "${GITHUB_SHA::7}"`.
   - Exports the resolved immutable `image_digest` (`us-central1-docker.pkg.dev/.../wiki-chase-game@sha256:<HEX>`) as a job output.
2. **`deploy-staging` (`needs: build-and-attest`):**
   - Runs `./scripts/gcp/deploy-env.sh --env staging --image "${image_digest}"`.
   - Runs `./scripts/gcp/smoke-test.sh "${staging_url}"`.
3. **`deploy-prod` (`needs: [build-and-attest, deploy-staging]`):**
   - Runs only if Staging succeeded and (`workflow_dispatch` target is `staging-and-prod`, or trigger was `push`).
   - Runs `./scripts/gcp/deploy-env.sh --env prod --image "${image_digest}" --skip-uptime` (passes `--skip-uptime` so the deployer SA does not require Monitoring write permissions).
   - Runs `./scripts/gcp/smoke-test.sh "${prod_url}"`.

#### Configured GitHub Actions Repository Variables (LIVE)

| Variable Name | Configured Value | Purpose |
| :--- | :--- | :--- |
| `GCP_PROJECT_ID` | `wiki-2-teams-game` | Target GCP project |
| `GCP_REGION` | `us-central1` | Cloud Build, Artifact Registry, and Cloud Run region |
| `GCP_AR_REPO` | `wiki-chase` | Artifact Registry Docker repository ID |
| `GCP_WIF_PROVIDER` | `projects/68475415985/locations/global/workloadIdentityPools/github-pool/providers/github-provider` | Keyless OIDC provider resource name |
| `GCP_DEPLOY_SA` | `wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com` | Impersonated deployer service account |
| `WIKI_CHASE_WIKI_USER_AGENT` | `WikiChase/0.1 (https://github.com/grigory93/wiki-chase-game)` | Runtime Wikimedia User-Agent env var |

---

### 3. Verified Cloud Build Stage (`cloudbuild.yaml` & `scripts/gcp/build.sh`)

`scripts/gcp/build.sh` orchestrates the remote build and supply-chain verification:

1. **Local Pre-Flight Secret Scan:** Runs `scan_for_secrets` (`scripts/gcp/common.sh`) before archiving source.
2. **Source Staging:** Uploads `.gcloudignore`-filtered source (~37 files) to `gs://wiki-2-teams-game-cb-source/source/`.
3. **Remote Cloud Build Steps (`cloudbuild.yaml`):**
   - `secret-scan`: Re-verifies no `.env` files, service account JSONs, PEM private keys, or API tokens exist in `/workspace`.
   - `lint-test-audit`: Installs `uv==0.9.7`, runs `uv sync --frozen`, `ruff check`, `ruff format --check`, `pytest -v`, and `pip-audit --skip-editable`.
   - `docker-build`: Builds the multi-stage non-root container from `Dockerfile` with OCI revision/source labels.
4. **Push, Provenance & Attestation:** Listing the image under top-level `images:` with `options.requestedVerifyOption: VERIFIED` causes Cloud Build to push to Artifact Registry, generate **SLSA Build Level 3** provenance, and sign the `built-by-cloud-build` Binary Authorization attestation.
5. **Immutable Digest Resolution & SBOM:** `build.sh` resolves `image_summary.fully_qualified_digest`, validates `^.+@sha256:[0-9a-f]{64}$`, and invokes `gcloud artifacts sbom export` (with retry backoff for Artifact Analysis discovery).

> [!IMPORTANT]
> **Why Build and Deploy Are Separate:** Cloud Build mints the `built-by-cloud-build` attestation only *after* the build finishes, and Binary Authorization rejects mutable tags (`:sha`, `:latest`). Decoupling `build.sh` from `deploy-env.sh` guarantees Production always receives a signed, immutable `@sha256` digest.

---

### 4. Deployment Scripts & Manual Workstation Workflows

All operational scripts live under [`scripts/gcp/`](../scripts/gcp/) with [`deploy.sh`](../deploy.sh) as the top-level convenience wrapper:

| Script | Responsibility |
| :--- | :--- |
| [`deploy.sh`](../deploy.sh) | One-command wrapper: `build.sh` → `deploy-env.sh` → `smoke-test.sh`, or `--rollback` |
| [`scripts/gcp/common.sh`](../scripts/gcp/common.sh) | Shared defaults, secret scanning, digest & User-Agent validation |
| [`scripts/gcp/bootstrap.sh`](../scripts/gcp/bootstrap.sh) | Idempotent one-time project setup & security sync (APIs, AR + cleanup, GCS bucket, SAs, service-scoped Cloud Run IAM, WIF ref/workflow condition, 14 PromQL alerts) |
| [`scripts/gcp/build.sh`](../scripts/gcp/build.sh) | Pre-flight secret scan, verified Cloud Build submit, `@sha256` digest capture, SPDX 2.3 SBOM export |
| [`scripts/gcp/setup-binauthz.sh`](../scripts/gcp/setup-binauthz.sh) | Verifies `built-by-cloud-build` attestor, backs up existing policy, imports `ENFORCED_BLOCK_AND_AUDIT_LOG` policy |
| [`scripts/gcp/deploy-env.sh`](../scripts/gcp/deploy-env.sh) | Deploys immutable `@sha256` digest to `staging` or `prod` with probes, runtime SA, and BinAuthz flag |
| [`scripts/gcp/smoke-test.sh`](../scripts/gcp/smoke-test.sh) | End-to-end live verification (HTTP, security headers, immutable assets, REST API, live WSS join) |
| [`scripts/gcp/rollback.sh`](../scripts/gcp/rollback.sh) | Instant traffic rollback to previous (or named) ready revision + post-rollback smoke verification |

#### Common Manual Commands

```bash
export GCP_PROJECT_ID=wiki-2-teams-game
export GCP_REGION=us-central1

# 1. Recommended staged promotion (build once, deploy identical digest to staging then prod)
DIGEST_URI="$(./scripts/gcp/build.sh)"
STAGING_URL="$(./scripts/gcp/deploy-env.sh --env staging --image "${DIGEST_URI}")"
./scripts/gcp/smoke-test.sh "${STAGING_URL}"

PROD_URL="$(./scripts/gcp/deploy-env.sh --env prod --image "${DIGEST_URI}")"
./scripts/gcp/smoke-test.sh "${PROD_URL}"

# 2. Shorthand build + deploy + smoke test for a single environment
./deploy.sh --env staging
./deploy.sh --env prod
```

---

### 5. Automated Post-Deploy Smoke Verification (`scripts/gcp/smoke-test.sh`)

Every automated and manual deployment executes live end-to-end checks against the deployed Cloud Run URL before the rollout is considered successful:

1. **Health Endpoint:** `GET /health` returns HTTP `200` with `{"status":"ok"}`.
2. **Access Gate, Fragment Script & Query-Unlock Block (when `WIKI_CHASE_ACCESS_CODE` is set):** Verifies unauthenticated `GET /` (`401`) and `POST /api/rooms` (`401`), immutable `200` delivery of hashed `access_gate.js`, JSON + Firefox-style form `POST /access/unlock`, and HTTP `400` rejection of legacy `GET /?code=...`.
3. **Landing Page & Security Headers:** `GET /` returns HTTP `200` and asserts `Content-Security-Policy`, `Strict-Transport-Security` (on HTTPS), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and `Permissions-Policy`.
4. **Immutable Static Assets:** Extracts a content-hashed `/assets/<hash>/...` URL from `/` and verifies HTTP `200` with `Cache-Control` containing `immutable`.
5. **Room Creation & Guest Invite Cookie:** `POST /api/rooms` (`{"mode":"solo"}`) returns HTTP `201`, and unauthenticated guest access to `/room/<CODE>` grants room-scoped `/api/wiki/*` access while blocking host `POST /api/rooms` (`403`).
6. **Upstream Wikimedia Connectivity:** `GET /api/wiki/search?q=Python&limit=3` returns HTTP `200` with non-empty results (verifying outbound egress and compliant User-Agent).
7. **Live WebSocket Upgrade & Join:** Opens a TLS RFC 6455 `wss://<host>/ws/<room_code>` connection, sends a `join` frame, and verifies the server responds with an authoritative `room_state` frame.

---

### 6. Rollback Process (Target RTO < 2 Minutes)

Cloud Run retains immutable revisions; rolling back requires **no rebuild** and shifts 100% traffic immediately, followed by automatic smoke verification:

```bash
# Auto-select the immediately preceding ready Production revision and verify health:
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/rollback.sh --env prod

# Or target a specific revision explicitly:
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./deploy.sh --rollback <REVISION_NAME>

# Roll back Staging:
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/rollback.sh --env staging
```

> **Note:** Because V1 holds active room state in memory, both forward rollouts and rollbacks reset active in-memory rooms; schedule routine Production releases during low-traffic windows.

---

### 7. Deployment Troubleshooting Quick Reference

| Symptom | Likely Cause | Diagnostic / Resolution |
| :--- | :--- | :--- |
| **Prod deploy blocked by Binary Authorization** | Image deployed by mutable tag instead of `@sha256`, or built locally outside Cloud Build | Inspect `gcloud container binauthz attestations list --artifact-url="https://<DIGEST>"` and rebuild via `./scripts/gcp/build.sh` |
| **Cloud Build fails with `INVALID_ARGUMENT`** | Missing `logging: CLOUD_LOGGING_ONLY` with custom service account | Confirm `options.logging: CLOUD_LOGGING_ONLY` in `cloudbuild.yaml` and `roles/logging.logWriter` on `wiki-chase-builder` |
| **GitHub Actions WIF auth fails** | Missing repo variable or branch from a fork outside `grigory93/wiki-chase-game` | Verify `gh variable list` and confirm WIF provider CEL condition matches repository |
| **Smoke test fails on `/health` or WebSocket** | Container crash on boot or missing env var | Read revision logs: `gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="wiki-chase-game" AND severity>=WARNING' --project=wiki-2-teams-game --limit=30 --quiet` |
| **SBOM export returns `NOT_FOUND`** | Container Scanning API not enabled or discovery scan still running | Verify `containerscanning.googleapis.com` is enabled; re-run `gcloud artifacts sbom export --uri="<DIGEST>" --project=wiki-2-teams-game` after ~15s |
