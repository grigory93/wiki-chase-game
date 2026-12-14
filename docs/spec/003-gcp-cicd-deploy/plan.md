# Implementation Plan: Google Cloud CI/CD Pipeline, Operational Tooling & Production Deployment

**Source Spec:** [docs/spec/003-gcp-cicd-deploy/SPEC.md](./SPEC.md)  
**Branch:** `feat/gcp-ship-deploy`  
**Target GCP Project:** `wiki-2-teams-game` (`68475415985`, `us-central1`)

---

## 1. Overview

Deliver an end-to-end, GCP Well-Architected CI/CD and launch system for **Wiki Chase** in thin, verified increments: first codify the verified Cloud Build pipeline, `.gcloudignore`, and modular deployment/verification scripts; next add GitHub Actions keyless WIF CD, Binary Authorization & Artifact Registry policies, Terraform IaC templates, and operational runbooks/ADRs; finally execute the live GCP bootstrap, verified build + SBOM export, Staging deployment + smoke test, Binary Authorization enforcement, Production deployment + smoke test, Cloud Monitoring setup, and GitHub variable configuration.

---

## 2. Pipeline Architecture Plan (YAML — `google-cicd-pipeline-design`)

```yaml
pipeline_name: "wiki-chase-gcp-cicd"
pattern: "trunk-based-ci-verified-build-and-staged-immutable-cd"
project_id: "wiki-2-teams-game"
region: "us-central1"
repository: "https://github.com/grigory93/wiki-chase-game.git"
runtime_target: "Cloud Run"

security:
  authentication: "GitHub Actions OIDC Workload Identity Federation (keyless)"
  service_accounts:
    runtime: "wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com"
    builder: "wiki-chase-builder@wiki-2-teams-game.iam.gserviceaccount.com"
    deployer: "wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com"
  supply_chain:
    slsa_provenance: "requestedVerifyOption: VERIFIED"
    sbom: "SPDX 2.3 via gcloud artifacts sbom export"
    binary_authorization:
      enabled_on: ["prod"]
      exempt_on: ["staging"]
      enforcement_mode: "ENFORCED_BLOCK_AND_AUDIT_LOG"
      attestor: "projects/wiki-2-teams-game/attestors/built-by-cloud-build"
      immutable_digest_required: true

stages:
  ci_pr_checks:
    type: "github-actions"
    file: ".github/workflows/ci.yml"
    triggers: ["pull_request", "push:main"]
    steps:
      - "secret-scan"
      - "ruff check & format check"
      - "pytest"
      - "pip-audit"
      - "docker build validation"

  build_and_attest:
    type: "cloud-build"
    file: "cloudbuild.yaml"
    service_account: "wiki-chase-builder@wiki-2-teams-game.iam.gserviceaccount.com"
    options:
      logging: "CLOUD_LOGGING_ONLY"
      requestedVerifyOption: "VERIFIED"
    steps:
      - "ruff check & format check + pytest (uv)"
      - "docker build multi-stage image"
      - "push image to us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase/wiki-chase-game"
    post_build:
      - "resolve immutable @sha256 digest"
      - "export SPDX 2.3 SBOM via gcloud artifacts sbom export"
      - "Cloud Build auto-mints built-by-cloud-build attestation"

  deploy_staging:
    type: "cloud-run-deploy"
    service: "wiki-chase-game-staging"
    image_ref: "immutable @sha256 digest"
    binary_authorization: "disabled"
    public_access: true
    verify: "scripts/gcp/smoke-test.sh (HTTP + headers + REST API + WebSocket)"

  deploy_prod:
    type: "cloud-run-deploy"
    depends_on: ["deploy_staging"]
    service: "wiki-chase-game"
    image_ref: "same immutable @sha256 digest"
    binary_authorization: "default (ENFORCED_BLOCK_AND_AUDIT_LOG)"
    public_access: true
    verify: "scripts/gcp/smoke-test.sh + Cloud Logging error check"

  observability:
    uptime_check: "HTTPS /healthz on wiki-chase-game"
    alert_policies:
      - "Availability SLO Fast Burn (5xx)"
      - "Request Latency P95 > 500ms"
      - "Container Memory Saturation P95 >= 90% (OOM prevention)"
      - "Container CPU Saturation P95 > 85%"
      - "Container Instance Saturation Warning/Critical vs max_instances=1"
      - "Client Error Surge (4xx > 10%)"
```

---

## 3. Dependency Graph & Incremental Implementation Order

```text
Phase 1: Build & Supply-Chain Foundation
  ├── .gcloudignore
  ├── cloudbuild.yaml
  └── infra/gcp/ (binauthz-policy.yaml, ar-cleanup-policy.json, monitoring/alert-policies.json)
        │
        ▼
Phase 2: Modular Idempotent GCP Scripts
  ├── scripts/gcp/common.sh
  ├── scripts/gcp/bootstrap.sh
  ├── scripts/gcp/build.sh
  ├── scripts/gcp/setup-binauthz.sh
  ├── scripts/gcp/deploy-env.sh
  ├── scripts/gcp/smoke-test.sh
  ├── scripts/gcp/rollback.sh
  └── deploy.sh (upgraded wrapper)
        │
        ▼
Phase 3: GitHub Actions CD, Terraform IaC & Launch Docs
  ├── .github/workflows/ci.yml (add secret scan) + .github/workflows/cd.yml (keyless WIF)
  ├── infra/terraform/ (versions.tf, variables.tf, main.tf, monitoring.tf, outputs.tf, README.md)
  └── docs/adr/001-..., docs/runbooks/gcp-deployment-and-operations.md, README.md
        │
        ▼
Phase 4: Live GCP Provisioning, Deployment & End-to-End Verification
  ├── Execute bootstrap.sh (APIs, AR + cleanup, SAs, IAM, WIF, source bucket, monitoring)
  ├── Execute build.sh (verified Cloud Build + SLSA provenance + SPDX SBOM)
  ├── Deploy Staging + run smoke-test.sh
  ├── Execute setup-binauthz.sh (import ENFORCED_BLOCK_AND_AUDIT_LOG policy)
  ├── Deploy Production (--binary-authorization=default, @sha256 digest) + run smoke-test.sh
  ├── Configure GitHub Actions repository variables & push feat/gcp-ship-deploy
  └── Final Launch Verification (Cloud Logging, BinAuthz provenance/attestation, CI status)
```

---

## 4. Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Cloud Build `built-by-cloud-build` attestor does not exist before first verified build | High — `binauthz policy import` fails with `NOT_FOUND` | Bootstrap order strictly runs verified `build.sh` FIRST, confirms attestor exists, THEN runs `setup-binauthz.sh` and deploys `prod`. |
| Custom Cloud Build SA fails with `INVALID_ARGUMENT` or bucket permission error | High — builds fail immediately | Set `options.logging: CLOUD_LOGGING_ONLY`, create dedicated GCS source staging bucket `wiki-2-teams-game-cb-source`, pass `--gcs-source-staging-dir`, and grant builder SA `roles/storage.objectViewer` on that bucket. |
| Binary Authorization rejects mutable image tags | High — prod deploy fails | `deploy-env.sh` validates `^.+@sha256:[0-9a-f]{64}$` before invoking `gcloud run deploy`, and `build.sh` outputs the exact immutable digest URI. |
| `--no-invoker-iam-check` vs `--allow-unauthenticated` flag differences | Medium — deploy flag error | Validate exact `gcloud help run deploy` flags on SDK `545.0.0` before writing/running `deploy-env.sh`. |
| IAM propagation delay after creating new SAs/WIF bindings | Medium — transient `PERMISSION_DENIED` | Add brief verification/retry loops where appropriate in `bootstrap.sh` and `build.sh`. |
| Uncommitted user files (`docs/BACKLOG.md`, `docs/TOOLS.md`) accidentally committed | Medium — pollutes PR diff | Explicitly stage files by path on every atomic commit; verify `git status` before pushing. |
| Single-instance in-memory room loss during rollout | Medium — active games reset on new revision | Document low-traffic rollout window & instant `--rollback` procedure in runbook; keep `--max-instances=1` enforced in all deploy configs. |
