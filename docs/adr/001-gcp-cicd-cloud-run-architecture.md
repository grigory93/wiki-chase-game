# ADR 001: Google Cloud CI/CD, Supply-Chain Security & Cloud Run Architecture

- **Status:** Accepted
- **Date:** 2026-12-14
- **Iteration:** [003-gcp-cicd-deploy](../spec/003-gcp-cicd-deploy/SPEC.md)

---

## Context

**Wiki Chase** is a real-time multiplayer Wikipedia link-racing game built with FastAPI, Uvicorn, Jinja2, and WebSockets. Active rooms, race traces, and WebSocket connections are stored in process memory (zero database in V1). We need a repeatable, secure, low-cost Google Cloud Platform (GCP) deployment architecture and CI/CD pipeline aligned with the Google Cloud Well-Architected Framework (Security, Operational Excellence, Reliability, and Cost Optimization).

## Decisions

### 1. Compute Target: Google Cloud Run (Single-Instance, Scale-to-Zero)
- **Choice:** Deploy two Cloud Run services in `us-central1` — `wiki-chase-game-staging` (staging) and `wiki-chase-game` (production) — each configured with `--max-instances=1`, `--min-instances=0`, `--concurrency=100`, `--timeout=3600`, `1 vCPU`, `512Mi` RAM, HTTP startup/liveness probes on `/healthz`, and `--no-invoker-iam-check` for public browser access.
- **Rationale:** Matches V1 in-memory room state without requiring Redis/Memorystore, supports 60-minute WebSocket sessions natively via Cloud Run GFE, scales to zero when idle (FinOps), and avoids GKE cluster management overhead.
- **Trade-off:** Deploying a new revision replaces the single active instance and resets any in-progress games; mitigated by rolling out during low-traffic windows and testing in Staging first.

### 2. Verified Supply Chain: Cloud Build SLSA Provenance + SPDX SBOM + Binary Authorization
- **Choice:** Build and push images exclusively via **Cloud Build** (`cloudbuild.yaml`) using `options.requestedVerifyOption: VERIFIED`, `options.logging: CLOUD_LOGGING_ONLY`, and top-level `images:` into regional **Artifact Registry** (`us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase`) with automated cleanup policies. Separate the build stage from deployment so Cloud Build finishes and signs the `built-by-cloud-build` attestation before promotion. Export SPDX 2.3 SBOMs (`gcloud artifacts sbom export`). Deploy Staging without Binary Authorization for fast iteration, and enforce **Binary Authorization** (`ENFORCED_BLOCK_AND_AUDIT_LOG`, `--binary-authorization=default`) on Production using the exact immutable `@sha256:<HEX>` digest.
- **Rationale:** Guarantees only tested, linted, Cloud-Build-verified container digests can ever run in production, preventing ad-hoc or tampered image pushes.

### 3. Zero-Trust Identity: Dedicated Least-Privilege SAs + Keyless GitHub Actions WIF
- **Choice:** Create three distinct user-managed service accounts (`wiki-chase-runtime`, `wiki-chase-builder`, `wiki-chase-deployer`) and never use the default Compute Engine service account or static JSON keys. Authenticate GitHub Actions via OIDC **Workload Identity Federation** constrained by `assertion.repository == 'grigory93/wiki-chase-game'`.
- **Rationale:** Eliminates long-lived credentials, limits blast radius (runtime SA holds zero project-level IAM roles; deployer SA cannot modify Binary Authorization policies), and satisfies Zero Trust & Shift-Left Security principles.

### 4. Provisioning & IaC Strategy
- **Choice:** Provide idempotent `gcloud` scripts (`scripts/gcp/*.sh`) for immediate execution on workstations without Terraform installed, alongside a complete Terraform IaC mirror (`infra/terraform/`) using Google Provider `>= 7.20.0`, GCS versioned remote state, additive IAM members, and the full Cloud Run PromQL SRE alerting suite.
- **Rationale:** Delivers immediate operational readiness today while giving the team a clean, standards-compliant path to Terraform state management whenever desired.

## Consequences

- Every production deployment must pass CI (`ruff`, `pytest`, `pip-audit`, secret scan), verified Cloud Build, Staging deployment, and live HTTP + WebSocket smoke verification before promoting the identical `@sha256` digest to Production.
- Direct local `docker push` images without a Cloud Build `built-by-cloud-build` attestation will be automatically blocked by Binary Authorization on Production.
