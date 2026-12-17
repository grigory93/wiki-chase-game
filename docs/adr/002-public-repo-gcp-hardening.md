# ADR 002: Public-Repository GCP Supply-Chain, WIF/IAM, Access-Gate & FinOps Hardening

- **Status:** Accepted
- **Date:** 2026-12-17
- **Iteration:** [009-gcp-public-repo-hardening](../spec/009-gcp-public-repo-hardening/SPEC.md)
- **Supersedes / Extends:** [ADR 001](./001-gcp-cicd-cloud-run-architecture.md)

---

## Context

Because `grigory93/wiki-chase-game` is a **public GitHub repository** containing exact Google Cloud project identifiers (`wiki-2-teams-game`, project number `68475415985`), live Cloud Run URLs, IAM topology, and CI/CD automation, external adversaries have full white-box visibility into every public endpoint, rate-limiter threshold, and GitHub Actions workflow. A public-repo GCP security audit identified six defense-in-depth hardening requirements across CI/CD supply chain, OIDC Workload Identity Federation (WIF), Cloud Run deployer IAM blast radius, passcode unlock griefing/logging, WebSocket connection exhaustion, and dual-environment FinOps monitoring.

## Decisions

### 1. Immutable 40-Hex GitHub Actions Pinning + `production` Environment Gate
- **Choice:** Pin every third-party GitHub Action in `.github/workflows/ci.yml` and `.github/workflows/cd.yml` to its verified 40-character Git commit SHA (tracked weekly by `.github/dependabot.yml` across `github-actions`, `uv`, and `docker`), enforce `id-token: none` on PR CI, and gate `cd.yml` `deploy-prod` behind GitHub Environment `production`.
- **Rationale:** Eliminates mutable tag hijacking (`@v4`, `@v2`, `@v5`) in a public repo where `cd.yml` holds `id-token: write` to exchange OIDC tokens for GCP credentials.

### 2. Defense-in-Depth WIF CEL Claim Restriction & Service-Scoped Cloud Run Deployer IAM
- **Choice:**
  1. Map `attribute.workflow_ref = assertion.workflow_ref` on `github-provider` and tighten `attribute_condition` to:
     `assertion.repository == 'grigory93/wiki-chase-game' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v')) && assertion.workflow_ref.startsWith('grigory93/wiki-chase-game/.github/workflows/cd.yml@')`
     (applying `update-oidc` idempotently in `scripts/gcp/bootstrap.sh`).
  2. Replace project-wide `roles/run.admin` on `wiki-chase-deployer` with project-level `roles/run.viewer` plus service-level `roles/run.admin` (`google_cloud_run_v2_service_iam_member` / `gcloud run services add-iam-policy-binding`) strictly on `wiki-chase-game-staging` and `wiki-chase-game`.
- **Rationale:** Prevents any feature-branch or non-CD workflow in the public repo from ever exchanging an OIDC token for GCP access, and ensures `wiki-chase-deployer` cannot create rogue Cloud Run services (e.g., Binary-Authorization-exempt containers for cryptomining) anywhere else in the project.
- **Trade-offs & Operational Controls:**
  - Because `build-and-attest` and `deploy-staging` authenticate via `vars.GCP_DEPLOY_SA` before `deploy-prod` enters GitHub Environment `production`, a shared `wiki-chase-deployer` identity still holds `roles/run.admin` on `wiki-chase-game` (which in standalone GCP projects without Organization Policy `constraints/run.allowedBinaryAuthorizationPolicies` permits `--clear-binary-authorization`) and `roles/secretmanager.secretAccessor` on the shared `wiki-chase-access-code`. Branch protection on `main` **and** a GitHub tag-protection ruleset restricting `v*` tag creation are therefore primary security controls; `.github/workflows/cd.yml` also supports an optional `vars.GCP_PROD_DEPLOY_SA` override on `deploy-prod` if the operator splits staging and production deployer service accounts in the future.
  - Because `infra/terraform/main.tf` intentionally uses additive `google_project_iam_member` bindings (never authoritative `google_project_iam_policy`), adopting Terraform against an existing `bootstrap.sh`-created project requires running `./scripts/gcp/bootstrap.sh` (or `gcloud projects remove-iam-policy-binding wiki-2-teams-game --member="serviceAccount:wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com" --role="roles/run.admin" --condition=None`) once to remove the legacy unmanaged project-level `roles/run.admin` binding.

### 3. Grief-Resistant Global Unlock Surge Gate & Zero-Log `/#code=...` Fragment Links
- **Choice:**
  1. Disable `GET /?code=...` query-string unlock by default (`WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK=false`, returning HTTP `400` with `Cache-Control: no-store` and guidance) and replace operator share links (`scripts/gcp/access-code.sh`) with URL fragments (`/#code=<ENCODED>`), handled under strict `script-src 'self'` CSP by `static/js/access_gate.js` (`history.replaceState` URL scrub + `POST /access/unlock`).
  2. Separate per-IP/`/64` lockout (`10` failures / `300s`, `max_keys=10000`) and baseline coarse-subnet lockout (`20` failures / `300s` per IPv4 `/24` or IPv6 `/48`, `max_keys=65536`) from global surge (`100` failures / `60s`, accounting for in-flight verifications): during global surge, enforce a 1-strike coarse-subnet (`/24` IPv4, `/48` IPv6) gate + synchronous in-flight subnet deduplication so distributed botnets and single-VPS IPv6 `/48` sweeps get at most 1 wrong guess before HTTP `429`, while clean-subnet hosts and `cd.yml` `smoke-test.sh` verify directly against cached in-memory SHA-256 without lockout or queue starvation.
- **Rationale:** RFC 3986 URL fragments are never transmitted in HTTP request lines or recorded in Cloud Run GFE `requests` logs, eliminating plaintext passcode leakage in Cloud Logging while preventing unauthenticated attackers from griefing legitimate hosts or CI smoke tests via global `429` saturation.
- **Trade-off:** Hosts switching from legacy `/?code=...` bookmarks must use `/#code=...` or the passcode form (legacy `/?code=...` remains available only via explicit `WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK=true` opt-in).

### 4. WebSocket Pre-`accept()` Room Check, Per-IP Handshake Throttle, Pre-Join Timeout/Strike Cap & Separate Unjoined Pool
- **Choice:** Reject WebSockets for non-existent rooms before `websocket.accept()`, throttle handshake rate per IP (`60/min`), enforce a `10s` pre-join deadline (`JOIN_TIMEOUT` + `1008`) and `3`-strike pre-join error limit, and track unjoined handshaking sockets in atomic bounded FIFO eviction pools (`max_ws_unjoined_per_room=8`, `max_ws_unjoined_global=24`) separate from joined room capacity (`max_ws_connections_per_room=28`).
- **Rationale:** Protects the single-instance Cloud Run concurrency ceiling (`--concurrency=100`) and prevents unjoined socket floods from starving active 20-player rooms or `4001` duplicate-tab session takeovers.

### 5. Dual-Environment SRE/FinOps Surge Alerts & Optional Cloud Billing Budget IaC
- **Choice:** Monitor **both** `wiki-chase-game` and `wiki-chase-game-staging` across Terraform (`monitoring.tf`) and `infra/gcp/monitoring/alert-policies.json` (14 PromQL policies total, adding `>3x` Traffic Surge and `>3x` FinOps Billable Instance Time Surge, synced via non-destructive `PATCH` + `updateMask`), plus optional `google_monitoring_notification_channel.email` and `google_billing_budget.project_finops` (`50%`, `90%`, `100%` actual + `100%` forecasted spend thresholds via aliased `google.billing` quota-project provider).
- **Rationale:** Staging's public URL is equally visible in the public repo and exempt from Binary Authorization; dual-environment FinOps telemetry and billing budgets ensure wallet-exhaustion anomalies are detected immediately.

## Consequences

- Re-running `GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/bootstrap.sh` (or `terraform apply`) idempotently upgrades the live WIF OIDC provider condition, scopes `wiki-chase-deployer` Cloud Run admin bindings to the two services, and syncs all 14 PromQL alert policies without overwriting existing notification channels.
- Automated regression tests in `tests/test_security.py` and `tests/test_access_gate.py` continuously enforce SHA pinning, WIF/IAM invariants, secret-scan rules, surge anti-griefing, `/#code=` fragment handling, and WebSocket concurrency limits on every PR.
