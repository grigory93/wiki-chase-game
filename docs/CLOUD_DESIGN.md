# Google Cloud Architecture & Design — `wiki-2-teams-game`

**Project ID:** `wiki-2-teams-game` (Number: `68475415985`, Billing: Active)  
**Primary Region:** `us-central1`  
**Snapshot Date:** 2026-12-14  
**Scope:** Google Cloud Platform (GCP) infrastructure, networking, identity, supply-chain security, observability, and deployment architecture only.

---

## Part 1: Overall GCP Design (Quick Understanding)

### Architecture at a Glance

The GCP environment is a **single-region (`us-central1`), serverless, zero-trust deployment** built on managed Google Cloud services with no VMs, no managed databases, and no long-lived credentials:

1. **Compute & Ingress (Cloud Run):** Two managed Cloud Run services (`staging` and `prod`) behind Google Front End (GFE) managed HTTPS/WSS. Both are constrained to a single container instance (`max=1`, `min=0`) with a `3600s` timeout to host stateful WebSocket workloads while scaling to zero when idle.
2. **Build & Artifact Supply Chain (Cloud Build + Artifact Registry):** Source code is uploaded to a private regional GCS staging bucket and built remotely by Cloud Build using a dedicated builder identity, producing **SLSA Build Level 3** provenance and immutable `@sha256` container images stored in regional Artifact Registry with automated retention policies.
3. **Admission Control (Binary Authorization):** Cloud Build automatically signs a `built-by-cloud-build` attestation on every built digest. Staging bypasses admission control for fast iteration; Production enforces attestation verification (`ENFORCED_BLOCK_AND_AUDIT_LOG`) on immutable digests so unverified images cannot deploy.
4. **Keyless Identity & Least Privilege (IAM + WIF):** Three dedicated user-managed service accounts isolate build, deploy, and runtime responsibilities (the default Compute Engine SA is unused, and zero JSON keys exist). External CI/CD authenticates via **OIDC Workload Identity Federation (WIF)** locked to `grigory93/wiki-chase-game`, `refs/heads/main` / `refs/tags/v*`, and `.github/workflows/cd.yml`, with Cloud Run `roles/run.admin` scoped strictly to `wiki-chase-game-staging` and `wiki-chase-game`.
5. **Observability & FinOps (Cloud Monitoring + Cloud Logging + Billing Budgets):** Cloud Build writes exclusively to Cloud Logging; Cloud Run exports revision logs and telemetry to Cloud Monitoring, backed by 14 PromQL SRE/FinOps alert policies (7 policies × 2 services, including `>3x` Traffic Surge and `>80%` over `6h` Sustained Billable Instance Pinning), an HTTPS `/health` uptime check, and optional Cloud Billing budget IaC.

### Overall GCP Topology

```mermaid
flowchart TB
    Internet["Public Internet (HTTPS / WSS)"]
    ExtAPI["External Upstream HTTPS API"]
    GH["GitHub Actions (OIDC Token)"]

    subgraph GCP["GCP Project: wiki-2-teams-game (us-central1)"]
        subgraph Identity["Identity & Federation (Global)"]
            WIF["Workload Identity Pool & OIDC Provider (github-pool / github-provider)"]
            DeploySA["SA: wiki-chase-deployer"]
            BuilderSA["SA: wiki-chase-builder"]
            RuntimeSA["SA: wiki-chase-runtime"]
        end

        subgraph SupplyChain["Build, Registry & Admission Control"]
            Bucket["Cloud Storage (gs://wiki-2-teams-game-cb-source)"]
            CB["Cloud Build (SLSA L3 VERIFIED)"]
            AR["Artifact Registry (wiki-chase Docker Repo)"]
            BinAuthz["Binary Authorization (ENFORCED: built-by-cloud-build)"]
        end

        subgraph Compute["Serverless Compute (Cloud Run + GFE TLS)"]
            Staging["Cloud Run: wiki-chase-game-staging (LIVE - BinAuthz Exempt)"]
            Prod["Cloud Run: wiki-chase-game (LIVE - BinAuthz Enforced)"]
        end

        subgraph Telemetry["Observability"]
            Logs["Cloud Logging"]
            Mon["Cloud Monitoring (14 PromQL Alerts + Prod Uptime Check)"]
        end
    end

    Internet -->|"TLS 1.3 / WSS"| Staging
    Internet -->|"TLS 1.3 / WSS"| Prod
    Staging -->|"Outbound HTTPS"| ExtAPI
    Prod -->|"Outbound HTTPS"| ExtAPI

    GH -->|"OIDC Exchange"| WIF
    WIF -->|"Impersonate"| DeploySA
    DeploySA -->|"Stage Source"| Bucket
    DeploySA -->|"Submit Build"| CB
    CB -.->|"Runs as"| BuilderSA
    CB -->|"Read Archive"| Bucket
    CB -->|"Push @sha256 + SLSA L3"| AR
    CB -->|"Sign Attestation"| BinAuthz
    CB -->|"Build Logs"| Logs

    DeploySA -->|"Deploy @sha256"| Staging
    DeploySA -->|"Deploy @sha256"| Prod
    BinAuthz -.->|"Verify Digest (Prod)"| Prod
    Staging -.->|"Runs as"| RuntimeSA
    Prod -.->|"Runs as"| RuntimeSA
    Staging -->|"Pull Image"| AR
    Prod -->|"Pull Image"| AR
    Compute -->|"Revision Logs"| Logs
    Compute -->|"Metrics"| Mon
```

### Current Live State Summary

| GCP Layer | Resource(s) | Live State |
| :--- | :--- | :--- |
| **APIs** | 13 core GCP APIs enabled (`run`, `cloudbuild`, `artifactregistry`, `iam`, `iamcredentials`, `sts`, `logging`, `monitoring`, `containeranalysis`, `containerscanning`, `binaryauthorization`, `secretmanager`, `storage`) | **LIVE** |
| **Storage** | `gs://wiki-2-teams-game-cb-source` (`us-central1`) | **LIVE** |
| **Identity & WIF** | 3 dedicated SAs + `github-pool` / `github-provider` OIDC WIF | **LIVE** |
| **Artifact Registry** | `us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase` + 3 cleanup rules | **LIVE** |
| **Cloud Build** | Verified build `cb77744b-8304-466a-8b26-d58d720a7858` (SLSA L3, tag `b98e8b8`) | **LIVE** (`SUCCESS`) |
| **Binary Authorization** | Attestor `built-by-cloud-build` + Project Policy (`ENFORCED_BLOCK_AND_AUDIT_LOG`) | **LIVE & ENFORCED** |
| **Cloud Run (Staging)** | `wiki-chase-game-staging` (`wiki-chase-game-staging-00002-dtl`) | **LIVE** (`https://wiki-chase-game-staging-mpjw2pogiq-uc.a.run.app`) |
| **Cloud Run (Prod)** | `wiki-chase-game` (`wiki-chase-game-00001-gw7`, `--binary-authorization=default`) | **LIVE** (`https://wiki-chase-game-mpjw2pogiq-uc.a.run.app`) |
| **Cloud Monitoring** | 14 PromQL alert policies (7 × prod & staging) + HTTPS uptime check `wiki-chase-game-health-uptime` | **LIVE** (5 active; 14 synced on next `bootstrap.sh` run) |
| **GitHub Actions Variables** | 6 repository variables (`GCP_PROJECT_ID`, `GCP_REGION`, `GCP_AR_REPO`, `GCP_WIF_PROVIDER`, `GCP_DEPLOY_SA`, `WIKI_CHASE_WIKI_USER_AGENT`) | **LIVE** |

> For the step-by-step CI/CD pipeline, promotion flow, deployment scripts, smoke tests, and rollback procedures, see [`docs/CICD_DEPLOYMENT.md`](./CICD_DEPLOYMENT.md).

---

## Part 2: GCP Component Deep Dives

### 1. Compute & Ingress — Google Cloud Run

Cloud Run provides fully managed container execution, automatic regional TLS termination via Google Front End (GFE), HTTP/1.1 + WebSocket proxying, and revision-based traffic management.

#### Service Topology & Configuration

| Configuration Parameter | Staging (`wiki-chase-game-staging`) | Production (`wiki-chase-game`) | Cloud Design Rationale |
| :--- | :--- | :--- | :--- |
| **Live Status & Revision** | **LIVE** (`wiki-chase-game-staging-00002-dtl`, 100% traffic) | **LIVE** (`wiki-chase-game-00001-gw7`, 100% traffic) | Immutable revisions with atomic traffic routing |
| **Live Service URL** | `https://wiki-chase-game-staging-mpjw2pogiq-uc.a.run.app` | `https://wiki-chase-game-mpjw2pogiq-uc.a.run.app` | Managed GFE HTTPS/WSS endpoints |
| **Region & Ingress** | `us-central1`, `INGRESS_TRAFFIC_ALL` | `us-central1`, `INGRESS_TRAFFIC_ALL` | Co-located with Artifact Registry and Cloud Build to eliminate cross-region egress |
| **Public Access Control** | `--no-invoker-iam-check` (`invoker-iam-disabled: true`) | `--no-invoker-iam-check` (`invoker-iam-disabled: true`) | Google-recommended public Cloud Run pattern; avoids `allUsers` IAM bindings that conflict with Domain Restricted Sharing |
| **Instance Scaling** | `min=0`, `max=1` | `min=0`, `max=1` | Single-instance constraint preserves in-memory workload state; scale-to-zero minimizes idle cost |
| **Concurrency & Timeout** | `100` concurrent / `3600s` | `100` concurrent / `3600s` | Supports concurrent long-lived WebSocket connections up to Cloud Run's 60-minute limit |
| **Compute & Billing** | `1 vCPU`, `512Mi`, Startup CPU Boost ON, request-based CPU (`cpu_idle = true`) | `1 vCPU`, `512Mi`, Startup CPU Boost ON, request-based CPU (`cpu_idle = true`) | Fast cold starts while only billing CPU during active request handling |
| **Health Probes** | Startup (`GET /health:8080`, `2s/5s/3s`, 5 failures)<br>Liveness (`GET /health:8080`, `10s/30s/5s`, 3 failures) | Same | Uses `/health` (avoiding GFE-reserved `/healthz` routing) to gate traffic and restart stalled containers |
| **Service Identity** | `wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com` | `wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com` | Zero-privilege runtime identity |
| **Binary Authorization** | Cleared / Exempt | `--binary-authorization=default` | Allows rapid staging tests while enforcing supply-chain verification in prod |
| **Deployed Digest** | `sha256:1d6b9a8844df698baac31bc6b48295b9ea159059e3880b25941698f012a429f8` | Identical `@sha256` digest | Guarantees byte-for-byte parity between Staging and Production |
| **Resource Labels** | `app=wiki-chase-game, env=staging, managed-by=gcp-cicd` | `app=wiki-chase-game, env=prod, managed-by=gcp-cicd` | Supports FinOps cost attribution and filtering |

#### Revision Traffic & Rollback Model
- Each deploy creates an immutable Cloud Run revision pinned to an immutable `@sha256` digest and shifts 100% traffic only after the startup probe succeeds.
- Instant rollback shifts 100% traffic back to a prior ready revision (`gcloud run services update-traffic --to-revisions=<REV>=100`, target RTO < 2 minutes) via [`scripts/gcp/rollback.sh`](../scripts/gcp/rollback.sh).

---

### 2. Build & Artifact Supply Chain — Cloud Build, Artifact Registry & Container Analysis

#### Cloud Build Execution Architecture
- **Regional Execution (`us-central1`):** Builds execute via [`cloudbuild.yaml`](../cloudbuild.yaml) using default regional worker capacity (free-tier eligible) and custom user-managed service account `wiki-chase-builder@wiki-2-teams-game.iam.gserviceaccount.com`.
- **Mandatory Logging Option:** Sets `options.logging: CLOUD_LOGGING_ONLY` (required by Cloud Build for custom service accounts; avoids provisioning legacy default GCS log buckets).
- **SLSA Level 3 Provenance:** Sets `options.requestedVerifyOption: VERIFIED` alongside a top-level `images:` list so Google's `verified-builder` infrastructure generates signed in-toto SLSA provenance (`slsa_build_level: 3`).
- **Source Upload Hygiene:** [`.gcloudignore`](../.gcloudignore) strips `.git/`, `.venv/`, secrets, docs, and IaC files before archiving source to `gs://wiki-2-teams-game-cb-source/source/`.
- **Latest Verified Build:** Build `cb77744b-8304-466a-8b26-d58d720a7858` succeeded (`1m 07s`), pushing `wiki-chase-game:b98e8b8` (`sha256:1d6b9a8844df698baac31bc6b48295b9ea159059e3880b25941698f012a429f8`) with verified SLSA Level 3 provenance and Cloud Build attestation.

#### Artifact Registry Design & FinOps Lifecycle
- **Repository:** `projects/wiki-2-teams-game/locations/us-central1/repositories/wiki-chase` (format: `DOCKER`, ~80 MiB per image).
- **Automated Cleanup Policies ([`infra/gcp/ar-cleanup-policy.json`](../infra/gcp/ar-cleanup-policy.json)) — LIVE:**
  - `delete-untagged-images`: Deletes untagged manifests older than `604800s` (7 days).
  - `delete-stale-tagged-images`: Deletes tagged manifests older than `2592000s` (30 days).
  - `keep-latest-10-versions`: Protects the 10 most recent versions from deletion so rollback candidates always remain available.

#### Container Analysis & SPDX 2.3 SBOM Export
- `containeranalysis.googleapis.com` is **LIVE** and stores SLSA provenance and Binary Authorization attestation occurrences.
- `gcloud artifacts sbom export` requires an Artifact Analysis push discovery occurrence produced by `containerscanning.googleapis.com` (Container Scanning API). Enabling `containerscanning.googleapis.com` is currently optional/pending; once enabled, every pushed digest automatically receives vulnerability scans and exportable SPDX 2.3 SBOMs.

---

### 3. Admission Control — Binary Authorization

Binary Authorization enforces deploy-time cryptographic verification on Production Cloud Run so only container digests built by Cloud Build in `wiki-2-teams-game` can serve production traffic.

```mermaid
sequenceDiagram
    autonumber
    participant CB as Cloud Build (VERIFIED)
    participant AR as Artifact Registry
    participant CA as Container Analysis / BinAuthz
    participant Run as Cloud Run (Prod)

    CB->>AR: Push image & resolve @sha256 digest
    CB->>CA: Mint built-by-cloud-build attestation (after build completes)
    Note over CB,Run: Build and Prod Deploy run as separate stages
    Run->>CA: Evaluate projects/wiki-2-teams-game/policy on @sha256 digest
    CA-->>Run: Attestation valid (ALLOW) or missing/tag-only (BLOCK + Audit Log)
```

#### Design Decisions & Live State
- **Decoupled Build & Deploy Stages:** Because Cloud Build signs `built-by-cloud-build` only *after* a build job finishes, deployment never runs inside `cloudbuild.yaml`; deployment scripts and GitHub CD run as a separate downstream stage referencing the exact `@sha256:<64-hex>` digest.
- **Per-Service Opt-In Scoping:** Cloud Run evaluates the project singleton policy only when `--binary-authorization=default` is set on a service. Keeping the project `defaultAdmissionRule` fail-closed (`REQUIRE_ATTESTATION`) protects Production while leaving Staging (deployed with `--clear-binary-authorization`) unblocked.
- **Active Enforcement (LIVE):**
  - Attestor: `projects/wiki-2-teams-game/attestors/built-by-cloud-build`
  - Project Policy (`projects/wiki-2-teams-game/policy`, defined in [`infra/gcp/binauthz-policy.yaml`](../infra/gcp/binauthz-policy.yaml)): `globalPolicyEvaluationMode: ENABLE`, `evaluationMode: REQUIRE_ATTESTATION`, `enforcementMode: ENFORCED_BLOCK_AND_AUDIT_LOG`, `requireAttestationsBy: [projects/wiki-2-teams-game/attestors/built-by-cloud-build]`.
  - Production service annotation `run.googleapis.com/binary-authorization: default` is **active** on `wiki-chase-game`.

---

### 4. Identity, Access & Federation — IAM & Workload Identity Federation

#### Least-Privilege Service Account Separation (LIVE)

The architecture strictly avoids the default Compute Engine service account (`68475415985-compute@developer.gserviceaccount.com`) and prohibits static service account JSON keys.

| Service Account | Role in GCP | Project-Level IAM Roles | Resource-Scoped IAM Bindings |
| :--- | :--- | :--- | :--- |
| `wiki-chase-runtime` | Cloud Run execution identity | *(None)* | `roles/secretmanager.secretAccessor` on `wiki-chase-access-code`<br>`roles/iam.serviceAccountUser` granted to `wiki-chase-deployer` |
| `wiki-chase-builder` | Cloud Build execution identity | `roles/artifactregistry.writer`<br>`roles/logging.logWriter`<br>`roles/serviceusage.serviceUsageConsumer` | `roles/storage.objectViewer` on `gs://wiki-2-teams-game-cb-source`<br>`roles/iam.serviceAccountUser` granted to `wiki-chase-deployer` |
| `wiki-chase-deployer` | CI/CD orchestrator (GitHub WIF) | `roles/cloudbuild.builds.editor`<br>`roles/run.viewer`<br>`roles/artifactregistry.reader`<br>`roles/containeranalysis.occurrences.viewer`<br>`roles/logging.viewer`<br>`roles/serviceusage.serviceUsageConsumer` | Service-scoped `roles/run.admin` strictly on `wiki-chase-game-staging` & `wiki-chase-game`<br>`roles/secretmanager.secretAccessor` on `wiki-chase-access-code`<br>`roles/storage.objectAdmin` & `roles/storage.legacyBucketReader` on `gs://wiki-2-teams-game-cb-source`<br>`roles/iam.workloadIdentityUser` granted to GitHub WIF `principalSet` |

#### Separation-of-Duties Guardrails
- `wiki-chase-runtime` holds zero project-level IAM roles, zero GCS bucket access, and secret-level `roles/secretmanager.secretAccessor` strictly on `wiki-chase-access-code`.
- `wiki-chase-builder` cannot deploy to Cloud Run, read secrets, or read other buckets.
- `wiki-chase-deployer` cannot edit the project Binary Authorization policy (`roles/binaryauthorization.policyEditor`), IAM policies, or Cloud Monitoring alert configurations, and cannot create new Cloud Run services across the project (`roles/run.viewer` at project level; `roles/run.admin` strictly on `wiki-chase-game-staging` and `wiki-chase-game`). *(Note: without an Organization Policy `constraints/run.allowedBinaryAuthorizationPolicies` on standalone projects, service-level `roles/run.admin` can still toggle `--clear-binary-authorization` on `wiki-chase-game`; see [ADR 002](./adr/002-public-repo-gcp-hardening.md) for optional staging/prod deployer SA separation via `GCP_PROD_DEPLOY_SA`.)*

#### Keyless GitHub Actions OIDC WIF (LIVE)
- **Workload Identity Pool:** `projects/68475415985/locations/global/workloadIdentityPools/github-pool` (`ACTIVE`)
- **OIDC Provider:** `.../workloadIdentityPools/github-pool/providers/github-provider` (`ACTIVE`)
- **Issuer URI:** `https://token.actions.githubusercontent.com`
- **Mapped Attributes:** `google.subject=assertion.sub`, `attribute.actor=assertion.actor`, `attribute.repository=assertion.repository`, `attribute.ref=assertion.ref`, `attribute.workflow_ref=assertion.workflow_ref`
- **CEL Access Condition:** `assertion.repository == 'grigory93/wiki-chase-game' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v')) && assertion.workflow_ref.startsWith('grigory93/wiki-chase-game/.github/workflows/cd.yml@')` (rejects OIDC tokens from forks, feature branches, and non-CD workflows)
- **Impersonation Principal Set:** `principalSet://iam.googleapis.com/projects/68475415985/locations/global/workloadIdentityPools/github-pool/attribute.repository/grigory93/wiki-chase-game`

---

### 5. Object Storage — Cloud Storage (GCS)

- **Cloud Build Source Staging Bucket (`gs://wiki-2-teams-game-cb-source`) — LIVE:**
  - **Location:** `us-central1` (co-located with Cloud Build workers for zero cross-region transfer fees).
  - **Security Controls:** Uniform Bucket-Level Access enabled; Public Access Prevention enforced.
  - **FinOps Lifecycle:** Automatic object deletion after `7` days (`age: 7`) so source tarballs never accumulate indefinitely.
  - **Access Scope:** `wiki-chase-deployer` holds bucket-scoped `roles/storage.objectAdmin` to upload source archives; `wiki-chase-builder` holds bucket-scoped `roles/storage.objectViewer` to fetch them.
- **Terraform Remote State Bucket (`gs://tf-state-wiki-2-teams-game`) — Planned (IaC):**
  - Defined in [`infra/terraform/versions.tf`](../infra/terraform/versions.tf) and [`infra/terraform/README.md`](../infra/terraform/README.md) with Object Versioning enabled, uniform access, and public access prevention for future Terraform state adoption.

---

### 6. Observability & Operations — Cloud Monitoring & Cloud Logging

#### Cloud Monitoring PromQL Alert Policies (14 Policies Across Prod & Staging)
Provisioned in `wiki-2-teams-game` from [`infra/gcp/monitoring/alert-policies.json`](../infra/gcp/monitoring/alert-policies.json) (synced non-destructively via `PATCH` + `updateMask` in `scripts/gcp/bootstrap.sh`) targeting `monitored_resource="cloud_run_revision"` for **both** `wiki-chase-game` and `wiki-chase-game-staging` (auto-close `604800s`, labeled `created-with-google-skill=cloud-run-alert-configuration`):

| Alert Policy (per service) | Severity | Native Cloud Run Metric | Trigger Threshold & Retest Window |
| :--- | :--- | :--- | :--- |
| **Availability SLO Fast Burn (5xx)** | `critical` | `run.googleapis.com/request_count` | 5xx ratio `> 14.4x` of 99.9% SLO across 5m & 1h windows + `> 1 req/s` guard (`duration: 300s`) |
| **Request Latency SLO (P95)** | `warning` | `run.googleapis.com/request_latencies` | P95 `> 500ms` in `> 1%` of 5m windows over 1h (`duration: 300s`) |
| **Container Memory Saturation** | `critical` | `run.googleapis.com/container/memory/utilizations` | P95 memory `>= 90%` (`duration: 300s`, OOM Exit 137 guard) |
| **Container CPU Saturation** | `warning` | `run.googleapis.com/container/cpu/utilizations` | P95 CPU `> 85%` (`duration: 300s`, throttling guard) |
| **Client Error Surge (4xx)** | `warning` | `run.googleapis.com/request_count` | 4xx ratio `> 10%` with `> 5 req/s` min-volume guard (`duration: 300s`) |
| **Traffic Surge Anomaly (>3x)** | `warning` | `run.googleapis.com/request_count` | 5m rate `> 3x` 1h baseline with `> 15 req/s` guard (`duration: 300s`) |
| **FinOps Sustained Billable Instance Pinning (>80% / 6h)** | `warning` | `run.googleapis.com/container/billable_instance_time` | 6h moving average `> 80%` continuous billable time (`duration: 300s`, scale-to-zero denial guard) |

#### Extended SRE Alerting & FinOps Budget Suite (Terraform IaC)
[`infra/terraform/monitoring.tf`](../infra/terraform/monitoring.tf) extends the 14-policy direct-bootstrap baseline (7 policies × 2 services) with multi-window SLO and capacity policies plus an optional Cloud Billing monthly FinOps budget (`google_billing_budget.project_finops`), adding:
- Availability SLO Slow Burn (3d & 6h lookbacks, omitting `duration` per Cloud Monitoring >25h lookback rule)
- P99 Latency SLO (`> 1000ms`)
- Container Instance Ceiling Saturation Warning (`> 80%`) and Critical (`>= 95%`) automatically enabled when `max_instances > 1`
- Traffic Drop (`> 80%` drop vs. 1h baseline)

#### Uptime Monitoring (LIVE)
- **Active Check:** `wiki-chase-game-health-uptime` targeting `wiki-chase-game-mpjw2pogiq-uc.a.run.app` (`HTTPS GET /health:443`, SSL validation enabled, `10s` timeout, `900s` / `15m` period chosen so scale-to-zero Cloud Run remains FinOps-efficient).
- **Notification Channels:** Parameterized (`GCP_ALERT_CHANNELS` / `var.notification_channels`) and currently empty pending operator email/Slack/PagerDuty binding.

#### Cloud Logging Streams
- **Cloud Build Logs:** Streamed directly to Cloud Logging (`resource.type="build"`, `CLOUD_LOGGING_ONLY`).
- **Cloud Run Logs:** Structured container stdout/stderr and GFE request logs (`resource.type="cloud_run_revision"`).
- **Admission & IAM Audit Logs:** Binary Authorization policy denials and admin actions captured in `cloudaudit.googleapis.com`.

---

### 7. Provisioning Control Plane, Automation & IaC

| Layer | Implementation | Purpose |
| :--- | :--- | :--- |
| **Direct Idempotent Bootstrap & Ops (`gcloud`)** | [`scripts/gcp/bootstrap.sh`](../scripts/gcp/bootstrap.sh), [`build.sh`](../scripts/gcp/build.sh), [`setup-binauthz.sh`](../scripts/gcp/setup-binauthz.sh), [`deploy-env.sh`](../scripts/gcp/deploy-env.sh), [`rollback.sh`](../scripts/gcp/rollback.sh) | Active provisioning and deployment path (used when `terraform` CLI is not installed locally) |
| **Automated CD Pipeline** | [`.github/workflows/cd.yml`](../.github/workflows/cd.yml) | Keyless WIF pipeline: Cloud Build → Staging deploy + smoke test → Production BinAuthz deploy + smoke test |
| **Terraform IaC Mirror** | [`infra/terraform/`](../infra/terraform/README.md) (`versions.tf`, `variables.tf`, `main.tf`, `monitoring.tf`, `outputs.tf`) | Declarative HCL (`hashicorp/google >= 7.20.0`, additive `google_project_iam_member`, GCS remote backend) ready for Terraform adoption |
| **Operations & Decisions** | [`docs/runbooks/gcp-deployment-and-operations.md`](./runbooks/gcp-deployment-and-operations.md), [`docs/adr/001-gcp-cicd-cloud-run-architecture.md`](./adr/001-gcp-cicd-cloud-run-architecture.md), [`docs/adr/002-public-repo-gcp-hardening.md`](./adr/002-public-repo-gcp-hardening.md) | Launch checklist, SLO decision thresholds, LQL/PromQL queries, public-repo security hardening ADR, rollback runbook, teardown commands |

#### Remaining Optional / Post-Deploy Operator Actions
1. **Sync Hardened WIF, Service-Scoped IAM & 14 Dual-Env Alerts:** Re-run `GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/bootstrap.sh` once after merge to apply `providers update-oidc`, revoke legacy project-wide `roles/run.admin` in favor of service-scoped bindings, and provision the 9 new staging/FinOps alert policies.
2. **GitHub Branch, Tag (`v*`) & Environment Protection Rules:** Enforce PR review + status-check protection on `main` and tag-protection rulesets on `v*`, and optionally configure required reviewers (and dedicated `GCP_PROD_DEPLOY_SA`) on GitHub Environment `production`.
3. **Alert Channels & FinOps Billing Budget:** Bind email/Slack/PagerDuty channel IDs via `GCP_ALERT_CHANNELS` (or Terraform `alert_notification_email` / `billing_account_id`) and enable `containerscanning.googleapis.com` if automatic SPDX 2.3 SBOM export is desired on every push.

#### Future GCP Architecture Extensions (V2 Backlog)
- **Horizontal Scaling:** Add **Memorystore for Redis** + Direct VPC Egress to lift the Cloud Run `max_instances = 1` ceiling.
- **Perimeter & Custom Domain:** Front Cloud Run with a **Global External Application Load Balancer**, Google-managed SSL certificate, and **Cloud Armor** WAF/DDoS policy.
- **Managed Progressive Delivery:** Introduce **Cloud Deploy** for formal multi-target release pipelines and canary traffic splits.
