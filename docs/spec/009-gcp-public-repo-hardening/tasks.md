# Tasks 009: Public-Repository GCP Security, Supply-Chain & Abuse Hardening

Source plan: [plan.md](./plan.md)

## Phase 1: Foundation & Adversarial Design Check

- [x] **Task 1: Author Intent, Spec, Plan & Task Breakdown**
  - **Acceptance:** `docs/intent/gcp-public-repo-hardening.md`, `docs/spec/009-gcp-public-repo-hardening/{SPEC.md,plan.md,tasks.md}`, and `docs/spec/README.md` created and committed on `feat/gcp-public-repo-hardening`.
  - **Verify:** `git status --short` clean after commit.
  - **Files:** `docs/intent/gcp-public-repo-hardening.md`, `docs/spec/009-gcp-public-repo-hardening/*`, `docs/spec/README.md`

- [x] **Task 2: In-Flight Adversarial Doubt Review of Security Architecture (`doubt-driven-development`)**
  - **Acceptance:** Fresh-context `security-auditor` reviews the proposed contracts for global surge anti-griefing, `/#code=...` fragment unlock, WebSocket pre-join timeout/cap, and WIF/service-scoped Cloud Run IAM; all actionable findings reconciled into the implementation before code commits stand.
  - **Verify:** Doubt findings classified (`contract misread` / `valid + actionable` / `trade-off` / `noise`) and incorporated.
  - **Files:** `docs/spec/009-gcp-public-repo-hardening/{SPEC.md,plan.md}` (if updated)

- [x] **Task 3: Harden Ignore Files & Pre-Flight Secret Scanning**
  - **Acceptance:**
    - `.gitignore` and `.dockerignore` exclude Terraform local state/plans (`.terraform/`, `*.tfstate*`, `tfplan`, `tfdestroy`, `*.tfvars*`) and credential/key files (`*.pem`, `*.key`, `*credentials*.json`, `*service-account*.json`).
    - `scripts/gcp/common.sh` (`scan_for_secrets`) and `cloudbuild.yaml` (`secret-scan`) reject leaked Terraform state/plan files, `.pem`/`.key` files, Google OAuth tokens (`ya29.*`), and GitHub PATs (`ghp_*`, `github_pat_*`).
    - Automated test in `tests/test_security.py` asserts ignore rules and `scan_for_secrets` detection.
  - **Verify:** `.venv/bin/pytest tests/test_security.py -q`, `bash -n scripts/gcp/common.sh`, and `bash -c 'source scripts/gcp/common.sh && scan_for_secrets'`.
  - **Files:** `.gitignore`, `.dockerignore`, `scripts/gcp/common.sh`, `cloudbuild.yaml`, `tests/test_security.py`

### Checkpoint 1: Foundation
- [x] All existing + new hygiene tests pass; `scan_for_secrets` passes cleanly on the workspace.

---

## Phase 2: Application & Access Gate Hardening (TDD)

- [x] **Task 4: Grief-Resistant Global Unlock Surge Gate & Zero-Log Fragment Unlock (`/#code=...`)**
  - **Acceptance:**
    - `AccessGateConfig` and `Settings` add `allow_query_code_unlock: bool = False` (default off; `GET /?code=...` returns `400` HTML gate with `no-store` and clear guidance, while `allow_query_code_unlock=True` preserves opt-in legacy redirect).
    - `_FailureRateLimiter` separates per-IP/`/64` lockout (`10` / `300s`, `max_keys=10000`) and baseline coarse-subnet lockout (`20` / `300s` per IPv4 `/24` or IPv6 `/48`, `max_keys=65536`) from global surge (`100` / `60s`): during global surge, enforce 1-strike `/24` & `/48` coarse-subnet lockout + synchronous `_in_flight_surge_subnets` deduplication while clean-subnet hosts and CI runners verify directly against cached in-memory SHA-256 (`200`/`303`).
    - `src/wiki_chase/static/js/access_gate.js` + `access_gate.html` support `/#code=<ENCODED>` fragment auto-unlock via `history.replaceState` + `POST /access/unlock` under strict CSP (`script-src 'self'`, zero inline styles/scripts).
    - `scripts/gcp/access-code.sh` emits `/#code=<ENCODED>` links; `scripts/gcp/smoke-test.sh` asserts `GET /?code=probe` returns `400` and hashed `access_gate.js` returns `200` immutable.
  - **Verify:** RED → GREEN `.venv/bin/pytest tests/test_access_gate.py tests/test_security.py tests/test_api_and_ws.py -v` and Node unit tests for `extractFragmentAccessCode`.
  - **Files:** `src/wiki_chase/config.py`, `src/wiki_chase/access_gate.py`, `src/wiki_chase/templates/access_gate.html`, `src/wiki_chase/static/js/access_gate.js`, `scripts/gcp/access-code.sh`, `scripts/gcp/smoke-test.sh`, `tests/test_access_gate.py`, `tests/test_api_and_ws.py`, `tests/test_security.py`

- [x] **Task 5: WebSocket Pre-Join Timeout, Strike Limit & Per-Room Concurrency Cap**
  - **Acceptance:**
    - `Settings` adds `ws_join_timeout_seconds` (`10.0`), `max_ws_connections_per_room` (`28`), `max_ws_unjoined_per_room` (`8`), `max_ws_unjoined_global` (`24`), and `max_ws_prejoin_errors` (`3`).
    - `RoomConnectionManager` enforces `acquire_unjoined_socket` / `release_unjoined_socket` with separate unjoined vs. joined pools so unjoined floods evict oldest unjoined sockets (`1008`) without starving 20-player rooms, `4001` duplicate-tab takeover, other rooms, or the 100-slot Cloud Run ceiling.
    - Non-existent rooms are rejected pre-`accept()` (`1008`), and unjoined WebSockets time out with `JOIN_TIMEOUT` + close `1008` after `ws_join_timeout_seconds` or after `max_ws_prejoin_errors` invalid pre-join frames.
  - **Verify:** RED → GREEN `.venv/bin/pytest tests/test_security.py tests/test_api_and_ws.py tests/test_review_regressions.py -v`.
  - **Files:** `src/wiki_chase/config.py`, `src/wiki_chase/ws_manager.py`, `src/wiki_chase/main.py`, `src/wiki_chase/static/js/app.js`, `tests/test_security.py`

### Checkpoint 2: Application Runtime Hardening
- [x] Full Python + Node test suite and Ruff lint/format checks pass cleanly.

---

## Phase 3: CI/CD Supply Chain, WIF/IAM, FinOps IaC & Docs

- [x] **Task 6: Harden GitHub Actions Supply Chain, WIF Ref Condition & Service-Scoped Deployer IAM**
  - **Acceptance:**
    - `.github/workflows/ci.yml` and `.github/workflows/cd.yml` pin all `uses:` actions to verified 40-char commit SHAs; `cd.yml` gates `deploy-prod` with `environment: production`; `.github/dependabot.yml` tracks `github-actions`, `uv`, and `docker`.
    - `infra/terraform/main.tf` and `scripts/gcp/bootstrap.sh` map `attribute.workflow_ref`, tighten WIF `attribute_condition` to `refs/heads/main` and `refs/tags/v*` (using `update-oidc` idempotently in `bootstrap.sh`), and scope `wiki-chase-deployer` Cloud Run admin access strictly to `wiki-chase-game-staging` and `wiki-chase-game` (`roles/run.viewer` at project level).
    - Automated test in `tests/test_security.py` enforces 40-hex SHA pinning, no `pull_request_target`, no `id-token: write` in `ci.yml`, and WIF/IAM invariants in Terraform.
  - **Verify:** `.venv/bin/pytest tests/test_security.py -v` and YAML/shell validation checks.
  - **Files:** `.github/workflows/ci.yml`, `.github/workflows/cd.yml`, `.github/dependabot.yml`, `infra/terraform/main.tf`, `scripts/gcp/bootstrap.sh`, `tests/test_security.py`

- [x] **Task 7: Dual-Environment FinOps & SRE Monitoring, Billing Budget IaC & ADR 002 Docs**
  - **Acceptance:**
    - `infra/terraform/variables.tf` monitors both `wiki-chase-game` and `wiki-chase-game-staging` by default and adds optional `alert_notification_email`, `billing_account_id`, and `monthly_budget_usd` variables.
    - `infra/terraform/monitoring.tf` wires optional `google_monitoring_notification_channel.email` into all alert policies and provisions optional `google_billing_budget.project_finops` (`50%`, `90%`, `100%` actual + forecasted thresholds).
    - `infra/gcp/monitoring/alert-policies.json` expands to 7 PromQL policies (adding Traffic Surge and FinOps Billable Instance Time Surge) covering both prod and staging, and `scripts/gcp/bootstrap.sh` `PATCH`es existing policies idempotently.
    - `docs/adr/002-public-repo-gcp-hardening.md`, `docs/CLOUD_DESIGN.md`, `docs/CICD_DEPLOYMENT.md`, `docs/runbooks/gcp-deployment-and-operations.md` (with mandatory Observability Analytics non-downgrade warning), `infra/terraform/README.md`, and `README.md` are updated accurately.
  - **Verify:** Full validation command suite (`.venv/bin/ruff check`, `.venv/bin/ruff format --check`, `.venv/bin/pytest -v`, `.venv/bin/pip-audit --skip-editable`, `bash -n`, YAML/JSON parse checks).
  - **Files:** `infra/terraform/{variables,monitoring,outputs,README}.tf/md`, `infra/gcp/monitoring/alert-policies.json`, `scripts/gcp/bootstrap.sh`, `docs/adr/002-public-repo-gcp-hardening.md`, `docs/CLOUD_DESIGN.md`, `docs/CICD_DEPLOYMENT.md`, `docs/runbooks/gcp-deployment-and-operations.md`, `README.md`

### Checkpoint 3: Pre-PR Multi-Axis Review & Live CI Gate
- [x] **Task 8: Fresh-Context Security & Code Reviews, Push Branch, Verify GitHub Actions CI & Open PR**
  - **Acceptance:**
    - `security-auditor` and `code-reviewer` subagents review the full diff against `main`; all Critical/Required findings resolved and spec/tasks marked complete.
    - Branch `feat/gcp-public-repo-hardening` pushed to `origin`, Pull Request opened against `main` via `gh pr create`, and live GitHub Actions `CI` workflow (`lint-and-test` + `docker-build`) verified `SUCCESS`.
  - **Verify:** `gh pr checks` reports all checks passing (`pass`).
  - **Files:** `docs/spec/009-gcp-public-repo-hardening/{SPEC.md,tasks.md}`, `docs/spec/README.md`
