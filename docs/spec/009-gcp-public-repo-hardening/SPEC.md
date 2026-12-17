# Spec: Public-Repository GCP Security, Supply-Chain & Abuse Hardening — V1

**Iteration:** `009-gcp-public-repo-hardening`  
**Status:** in_progress  
**Confirmed Intent:** [docs/intent/gcp-public-repo-hardening.md](../../intent/gcp-public-repo-hardening.md)  
**Base Specs:** [003-gcp-cicd-deploy/SPEC.md](../003-gcp-cicd-deploy/SPEC.md), [004-passcode-access-gate/SPEC.md](../004-passcode-access-gate/SPEC.md)  
**Branch:** `feat/gcp-public-repo-hardening`

---

## 1. Objective

Remediate all actionable findings from the public-repository GCP security & cloud penetration audit across five defense-in-depth layers—**Repository & Secret Hygiene**, **CI/CD Supply Chain & Zero-Trust WIF/IAM**, **Access Gate DoS & Zero-Log Fragment Unlock**, **WebSocket Concurrency & Handshake Bounds**, and **FinOps & Multi-Environment Monitoring**—without adding runtime dependencies or breaking unattended GitHub Actions CD deployments to `wiki-2-teams-game`.

### Explicit Assumptions (`using-agent-skills`)
1. **Workstation Execution Boundary:** `gcloud` and `terraform` are not installed on the current workstation (only `gh`, `git`, `node`, `uv`/`.venv` Python 3.12+ are local). All infrastructure changes are codified idempotently in `infra/terraform/*`, `infra/gcp/*`, and `scripts/gcp/*.sh`, validated via automated Python/Bash/YAML/JSON/HCL syntax & contract tests, and kept 100% compatible with the currently live `wiki-2-teams-game` CD pipeline both *before* and *after* an operator re-runs `bootstrap.sh` or `terraform apply`.
2. **Passcode URL Migration (`/?code=` → `/#code=`):** Because Cloud Run GFE records HTTP request query strings in Cloud Logging (`_Default`), query-string `GET /?code=...` unlock is disabled by default (`allow_query_code_unlock: bool = False`) and replaced by RFC 3986 fragment links (`/#code=<ENCODED>`) handled client-side via `POST /access/unlock`. An explicit `WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK=true` opt-in remains available for legacy compatibility if ever needed.
3. **Single-Instance Concurrency Invariant:** Cloud Run continues running `--max-instances=1` and `--concurrency=100` for V1 in-memory room state; WebSocket slot caps (`28` per room) and pre-join timeouts (`10s`) protect that 100-slot ceiling.

---

## 2. Tech Stack & Architecture Deltas

- **Backend:** Python 3.12+, FastAPI, Starlette ASGI Middleware, Uvicorn (`src/wiki_chase/{access_gate,config,main,ws_manager}.py`)
- **Frontend:** Vanilla ES Modules (`src/wiki_chase/static/js/access_gate.js`), Jinja2 (`src/wiki_chase/templates/access_gate.html`), strict CSP (`default-src 'self'; script-src 'self'; style-src 'self'`)
- **CI/CD & Supply Chain:** GitHub Actions (`.github/workflows/{ci,cd}.yml` pinned to 40-hex commit SHAs), Dependabot (`.github/dependabot.yml`), Google Cloud Build (`cloudbuild.yaml`, SLSA L3 `VERIFIED`)
- **GCP Infrastructure & Observability:** Terraform (`hashicorp/google >= 7.20.0`, `infra/terraform/{main,variables,monitoring,outputs}.tf`), `scripts/gcp/{common,bootstrap,access-code,smoke-test}.sh`, Cloud Monitoring PromQL (`infra/gcp/monitoring/alert-policies.json`)

---

## 3. Detailed Requirements & Behavioral Contracts

### 3.1 Repository, Docker & Cloud Build Secret Hygiene
- **`.gitignore` & `.dockerignore`:** Exclude Terraform local state and plan artifacts (`.terraform/`, `*.tfstate`, `*.tfstate.*`, `tfplan`, `tfdestroy`, `*.tfvars`, `*.tfvars.json`, `.terraformrc`, `terraform.rc`), private keys and credential JSONs (`*.pem`, `*.key`, `*credentials*.json`, `*service-account*.json`). `.dockerignore` additionally excludes `infra/`, `scripts/`, and `cloudbuild.yaml` from container build contexts.
- **`scan_for_secrets` (`scripts/gcp/common.sh` & `cloudbuild.yaml`):** Reject any untracked/tracked `.env` / `.env.*` (except `.env.example`), `*.tfstate*`, `tfplan`, `tfdestroy`, `*.pem`, `*.key`, service account JSONs, private key headers, Google API keys (`AIza...`), Google OAuth access tokens (`ya29.[0-9A-Za-z_-]{20,}`), and GitHub PATs (`ghp_...`, `github_pat_...`).

### 3.2 CI/CD Supply-Chain Pinning, Zero-Trust WIF & Service-Scoped Cloud Run IAM
- **Immutable Action SHA Pinning:** Pin every `uses:` step in `.github/workflows/ci.yml` and `.github/workflows/cd.yml` to its verified 40-character commit SHA with trailing version comment:
  - `actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4`
  - `astral-sh/setup-uv@d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86 # v5`
  - `google-github-actions/auth@c200f3691d83b41bf9bbd8638997a462592937ed # v2`
  - `google-github-actions/setup-gcloud@e427ad8a34f8676edf47cf7d7925499adf3eb74f # v2`
- **Automated Supply-Chain Policy Test & Dependabot:**
  - Add `.github/dependabot.yml` covering `github-actions`, `uv`, and `docker` on a weekly schedule.
  - Enforce in `tests/test_security.py` (and `ci.yml`) that all workflow `uses:` references match `@[0-9a-f]{40}`, `ci.yml` never requests `id-token: write`, and no workflow uses `pull_request_target`.
- **Production GitHub Environment Gate:** Configure `environment: production` on `deploy-prod` in `.github/workflows/cd.yml` so repository admins can attach required reviewers or deployment branch policies without workflow edits.
- **Zero-Trust WIF `attribute_condition`:**
  - Map `attribute.workflow_ref = assertion.workflow_ref` alongside `google.subject`, `attribute.actor`, `attribute.repository`, and `attribute.ref`.
  - Enforce CEL condition in both `infra/terraform/main.tf` and `scripts/gcp/bootstrap.sh`:
    ```cel
    assertion.repository == '<OWNER/REPO>' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v'))
    ```
  - Update `scripts/gcp/bootstrap.sh` so re-running against an existing WIF provider executes `gcloud iam workload-identity-pools providers update-oidc` to apply the hardened attribute mapping and CEL condition idempotently.
- **Least-Privilege Service-Scoped Cloud Run Deployer IAM:**
  - Replace project-wide `roles/run.admin` on `wiki-chase-deployer` in `infra/terraform/main.tf` with project-level read-only `roles/run.viewer` plus `google_cloud_run_v2_service_iam_member` bindings granting `roles/run.admin` **strictly** on `wiki-chase-game-staging` and `wiki-chase-game` (preventing creation of rogue unmonitored Cloud Run services, jobs, or worker pools).
  - Mirror this in `scripts/gcp/bootstrap.sh`: grant project-level `roles/run.viewer`; when both `wiki-chase-game-staging` and `wiki-chase-game` exist, bind service-level `roles/run.admin` on each and remove project-level `roles/run.admin` from `wiki-chase-deployer` (preserving project-level `roles/run.admin` only during initial greenfield bootstrap before the two services exist).

### 3.3 Access Gate Griefing Mitigation & Zero-Log Fragment Unlock (`/#code=...`)
- **Architectural Isolation Invariant:** `src/wiki_chase/access_gate.py` MUST continue to have zero imports from any `wiki_chase.*` module (enforced by AST test).
- **Zero-Log Fragment Unlock (`/#code=<ENCODED>`):**
  - `scripts/gcp/access-code.sh` outputs `https://<SERVICE_URL>/#code=<URL_ENCODED_CODE>` instead of `/?code=...`.
  - `src/wiki_chase/templates/access_gate.html` loads `<script type="module" src="{{ asset_base }}/js/access_gate.js"></script>`.
  - `src/wiki_chase/static/js/access_gate.js` exports `extractFragmentAccessCode(hash)` and, when `#code=...` is present on page load (`mode !== "room_not_found"` or any gate view with `#access-unlock-form`):
    1. Immediately scrubs the fragment from the URL bar and history via `window.history.replaceState(null, "", window.location.pathname + window.location.search)`.
    2. Submits `POST /access/unlock` (`Content-Type: application/json`, `Accept: application/json`, `credentials: "same-origin"`, body `{"code": extractedCode}`).
    3. On HTTP `200`, navigates via `window.location.replace("/")`; on error (`401`/`429`/`503`), surfaces the returned error message in `#access-gate-error` (`hidden = false`) and re-enables the submit button.
- **Query-String `GET /?code=...` Disabled by Default:**
  - Add `allow_query_code_unlock: bool = False` to `AccessGateConfig` and `Settings` (`WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK`).
  - When `allow_query_code_unlock` is `False` (default), any `GET /?code=...` request does **not** verify or grant a cookie; it renders `access_gate.html` with HTTP `400`, `Cache-Control: no-store`, and an explicit error message instructing the user to enter the code in the form or use a `/#code=...` unlock link.
  - When `allow_query_code_unlock` is `True`, legacy `GET /?code=...` verification and `303 /` redirect behavior continues to work.
- **Grief-Resistant Global Unlock Surge Protection:**
  - Expand `_FailureRateLimiter` default `max_keys` from `2000` to `10000` and separate `ip_retry_after_seconds(key)`, `global_retry_after_seconds()`, and `has_recent_failure(key)`.
  - Per-IP / IPv6-`/64` lockout (`10` failed attempts in `300s`) remains a hard pre-check rejecting all attempts (even with the valid passcode) from that IP/`/64` with HTTP `429` + `Retry-After`.
  - When global failures across all IPs reach `global_max_failed_attempts` (`100` in `60s`):
    - Any IP/`/64` with `>= 1` recent failure (`has_recent_failure(client_key)`) is immediately rejected with HTTP `429` + `Retry-After` before verification (**one-strike-per-IP** during active global surge).
    - Clean IPs (`0` recent failures) pass through a bounded serialized surge verifier (max `4` concurrent waiters; `global_surge_delay_seconds: float = 0.15` pacing under an `asyncio.Lock` — excess concurrent waiters beyond `4` receive HTTP `429` immediately). If the submitted passcode is **valid**, the clean-IP host (or CI `smoke-test.sh`) unlocks normally (`200` / `303` + host cookie); if **invalid**, the failure is recorded and HTTP `429` is returned immediately.

### 3.4 WebSocket Pre-Join Timeout & Per-Room Concurrency Cap
- **Configuration (`Settings` in `src/wiki_chase/config.py`):**
  - `ws_join_timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)`
  - `max_ws_connections_per_room: int = Field(default=28, ge=2, le=100)`
  - `max_ws_prejoin_errors: int = Field(default=3, ge=1, le=20)`
- **Per-Room Socket Cap (`RoomConnectionManager` in `src/wiki_chase/ws_manager.py`):**
  - Track all accepted open sockets per normalized room code (`try_acquire_socket(room_code, websocket, max_per_room) -> bool` and `release_socket(room_code, websocket)` in `finally:`).
  - When a room already has `max_ws_connections_per_room` open sockets, `websocket_endpoint` closes incoming sockets with code `1008` before `accept()` (or immediately on entry) so a single active room cannot starve the 100-connection Cloud Run container ceiling.
- **Pre-Join Handshake Deadline & Strike Limit (`websocket_endpoint` in `src/wiki_chase/main.py`):**
  - While `player_id is None`, `websocket.receive_text()` is wrapped in `asyncio.wait_for(..., timeout=cfg.ws_join_timeout_seconds)`. On `TimeoutError`, the server sends `{"type": "error", "code": "JOIN_TIMEOUT", "message": "Timed out waiting for room join."}` and closes the WebSocket with code `1008`.
  - Pre-join error frames (malformed JSON, oversized frame, non-`join` message while `player_id is None`, or failed `join` `RoomError`) increment a per-socket `prejoin_errors` counter; once `prejoin_errors >= cfg.max_ws_prejoin_errors`, the server sends the error frame and closes the WebSocket with code `1008`.

### 3.5 FinOps Budgets, Staging Monitoring & Documentation
- **Dual-Environment Cloud Monitoring (`infra/terraform/variables.tf` & `infra/gcp/monitoring/alert-policies.json`):**
  - Add `"wiki-chase-game-staging" = { max_instances = 1 }` alongside `"wiki-chase-game" = { max_instances = 1 }` in `var.cloud_run_services` in `infra/terraform/variables.tf`.
  - Expand `infra/gcp/monitoring/alert-policies.json` (provisioned by `scripts/gcp/bootstrap.sh`) from 5 to 7 policies—adding **Traffic Surge Anomaly (`> 3x` baseline)** and **FinOps Billable Instance Time Surge (`> 3x` baseline)**—and match both `wiki-chase-game` and `wiki-chase-game-staging` (`service_name=~"wiki-chase-game(-staging)?"`).
  - Update `scripts/gcp/bootstrap.sh` alert provisioning to `PATCH` existing alert policies by `displayName` (instead of skipping updates) so re-running `bootstrap.sh` upgrades PromQL queries and notification channels idempotently.
- **Notification Channel & Cloud Billing Budget IaC (`infra/terraform/variables.tf`, `infra/terraform/monitoring.tf`):**
  - Add optional `alert_notification_email: string = ""` to automatically provision a `google_monitoring_notification_channel` and attach it to all Cloud Monitoring alert policies alongside `var.notification_channels`.
  - Add optional `billing_account_id: string = ""` and `monthly_budget_usd: number = 25` to provision `google_billing_budget.project_finops` (`hashicorp/google-beta` or `google_billing_budget` in `hashicorp/google >= 7.20.0`) with 50%, 90%, and 100% actual and forecasted spend alert rules scoped to `projects/${data.google_project.main.number}`.
- **ADR & Operational Documentation:**
  - Add `docs/adr/002-public-repo-gcp-hardening.md` recording the public-repo threat model and architectural hardening decisions.
  - Update `docs/CLOUD_DESIGN.md`, `docs/CICD_DEPLOYMENT.md`, `docs/runbooks/gcp-deployment-and-operations.md` (including the mandatory Cloud Logging Observability Analytics non-downgrade warning), and `README.md`.

---

## 4. Commands

```bash
# Lint & formatting
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests

# Full unit, integration, security & JS syntax/module test suite
.venv/bin/pytest -v

# Dependency vulnerability audit
.venv/bin/pip-audit --skip-editable

# Shell syntax & pre-flight secret scan
bash -n deploy.sh scripts/gcp/*.sh
bash -c 'source scripts/gcp/common.sh && scan_for_secrets'

# GCP / CI config validation
python3 -c "import json, yaml; [yaml.safe_load(open(p)) for p in ('cloudbuild.yaml', 'infra/gcp/binauthz-policy.yaml', '.github/workflows/ci.yml', '.github/workflows/cd.yml', '.github/dependabot.yml')]; [json.load(open(p)) for p in ('infra/gcp/ar-cleanup-policy.json', 'infra/gcp/monitoring/alert-policies.json')]"
```

---

## 5. Project Structure Deltas

```text
.gitignore                                      # Add Terraform state/plan & key/credential exclusions
.dockerignore                                   # Add Terraform state/plan, key/credential, and infra/scripts exclusions
.github/
├── dependabot.yml                              # Weekly automated updates for github-actions, uv, and docker
└── workflows/
    ├── ci.yml                                  # SHA-pinned actions + workflow supply-chain verification
    └── cd.yml                                  # SHA-pinned actions + production GitHub Environment gate
cloudbuild.yaml                                 # Expanded pre-flight secret/tfstate/token scan
infra/
├── gcp/monitoring/alert-policies.json          # 7 PromQL policies (incl. Traffic & FinOps surges) across prod + staging
└── terraform/
    ├── main.tf                                 # Hardened WIF ref condition + service-scoped Cloud Run deployer IAM
    ├── monitoring.tf                           # Optional email notification channel + Cloud Billing FinOps budget
    ├── outputs.tf                              # Optional budget & notification channel outputs
    ├── variables.tf                            # Dual-service monitoring default + email & billing budget variables
    └── README.md                               # Document new FinOps & notification variables
scripts/gcp/
├── access-code.sh                              # Emit zero-log /#code=<ENCODED> fragment unlock links
├── bootstrap.sh                                # Idempotent WIF update-oidc, service-scoped Run IAM, alert policy PATCH
├── common.sh                                   # Expanded scan_for_secrets (tfstate, pem/key, ya29.*, github_pat_*)
└── smoke-test.sh                               # Assert ?code= rejection (400) and access_gate.js asset availability
src/wiki_chase/
├── access_gate.py                              # Grief-resistant global surge gate + default-off ?code= query unlock
├── config.py                                   # allow_query_code_unlock + WS join timeout / room socket cap settings
├── main.py                                     # WS pre-join timeout, pre-join error strike limit & per-room socket cap
├── static/js/access_gate.js                    # CSP-safe fragment (#code=...) extraction, URL scrub & POST /access/unlock
├── templates/access_gate.html                  # Form hook + module script tag for access_gate.js
└── ws_manager.py                               # Per-room open WebSocket tracking (try_acquire_socket / release_socket)
tests/
├── test_access_gate.py                         # Global surge anti-griefing, ?code= default-off + opt-in, fragment UI wiring
├── test_api_and_ws.py                          # Extend DOM template ID parity check across index, room, and access_gate
└── test_security.py                            # WS join timeout/cap, workflow SHA pinning, ignore/secret-scan, Node fragment tests
docs/
├── adr/002-public-repo-gcp-hardening.md        # ADR 002
├── CICD_DEPLOYMENT.md                          # Updated WIF, SHA pinning, and service-scoped IAM documentation
├── CLOUD_DESIGN.md                             # Updated security & monitoring posture
└── runbooks/gcp-deployment-and-operations.md   # Fragment unlock links, FinOps budget, and Cloud Logging safety runbook
```

---

## 6. Code Style & Conventions

- **Python:** Ruff (`E`, `F`, `I`, `B`, `UP`, `S`), full type annotations, zero `wiki_chase.*` imports inside `src/wiki_chase/access_gate.py`, explicit async locks/timeouts.
- **Frontend JS:** Pure ES Modules (`"use strict"` by module default), zero `localStorage`, zero `.style` mutations or `setAttribute("style", ...)`, every `getElementById("...")` matched to a real template `id`.
- **Terraform & Shell:** Lowercase HCL types, additive `*_iam_member` bindings only, `created-with-google-skill = "cloud-run-alert-configuration"` user labels on all alert policies, `set -euo pipefail` in Bash, and zero `CLOUDSDK_METRICS_REQUEST_ATTRIBUTION` strings committed in repository files.

---

## 7. Testing Strategy

1. **TDD Red-Green-Refactor (`pytest`):**
   - Access gate tests proving an 11-IP distributed brute-force surge (`>= 100` failures) throttles repeat/bad IPs with `429` (`1` strike per IP) while still allowing a clean-IP host with the valid passcode to unlock (`200`/`303`).
   - Access gate tests proving `GET /?code=...` returns `400` (`no-store`, zero cookie set) by default and `303` only when `allow_query_code_unlock=True`, and `access_gate.html` serves the hashed `access_gate.js` module.
   - Node.js unit test executing `extractFragmentAccessCode` from `src/wiki_chase/static/js/access_gate.js` across valid URL-encoded fragments, empty hashes, unrelated hashes, and malformed percent-encodings.
   - WebSocket hardening tests proving: (a) an unjoined WebSocket that sends nothing closes after `ws_join_timeout_seconds`, (b) an unjoined WebSocket sending `max_ws_prejoin_errors` invalid/unjoined frames is closed with `1008`, and (c) opening more than `max_ws_connections_per_room` sockets to one room rejects excess sockets while leaving other rooms functional.
   - Static repository security tests verifying `.gitignore` / `.dockerignore` patterns, GitHub Actions 40-char SHA pinning, absence of `pull_request_target` / `id-token: write` in `ci.yml`, and HCL/YAML/JSON validity.
2. **Adversarial Reviews (`doubt-driven-development` & `code-review-and-quality`):**
   - Fresh-context `security-auditor` doubt review on the security design & diff, plus `code-reviewer` five-axis review before opening the PR.
3. **Live GitHub Actions CI Verification:**
   - Push `feat/gcp-public-repo-hardening`, open the Pull Request against `main`, and verify all GitHub Actions CI checks pass green.

---

## 8. Boundaries

- **Always do:** Preserve `access_gate.py` architectural isolation; keep strict CSP headers; pin actions to verified commit SHAs; run `ruff`, `pytest`, `pip-audit`, `bash -n`, and `scan_for_secrets` before every commit/push.
- **Ask first:** Mutating live GCP IAM/WIF/Billing state directly, deleting any GCP resource, or adding third-party Python packages.
- **Never do:** Commit secrets or Terraform state; break unattended `cd.yml` compatibility with `wiki-2-teams-game`; weaken per-IP brute-force lockouts; or use `google_project_iam_policy`.

---

## 9. Success Criteria

- [ ] All tasks in `docs/spec/009-gcp-public-repo-hardening/tasks.md` implemented and verified via TDD.
- [ ] `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, `.venv/bin/pytest -v`, `bash -n deploy.sh scripts/gcp/*.sh`, and `scan_for_secrets` pass with zero errors.
- [ ] Fresh-context `security-auditor` and `code-reviewer` subagent reviews completed with all Critical and Required findings reconciled and resolved.
- [ ] Clean atomic commits pushed to `origin/feat/gcp-public-repo-hardening`, Pull Request opened against `main`, and remote GitHub Actions `CI` workflow verified green (`SUCCESS`).

---

## 10. Out of Scope (Deferred)

- Global External Application Load Balancer + Cloud Armor + Cloud CDN edge layer (V2 backlog).
- Multi-instance Redis/Memorystore distributed rate limiting and WebSocket pub/sub (V2 backlog).
- Google Identity-Aware Proxy (IAP) or OAuth user authentication.
