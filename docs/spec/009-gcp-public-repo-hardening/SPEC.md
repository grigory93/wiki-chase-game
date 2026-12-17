# Spec: Public-Repository GCP Security, Supply-Chain & Abuse Hardening — V1

**Iteration:** `009-gcp-public-repo-hardening`  
**Status:** implemented  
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
- **`.gitignore`, `.dockerignore` & `.gcloudignore`:** Exclude Terraform local state, workspace directories, variable files, and plan artifacts (`.terraform/`, `*.tfstate`, `*.tfstate.*`, `tfplan`, `tfdestroy`, `*.tfvars`, `*.tfvars.json`, `.terraformrc`, `terraform.rc`), plus private keys and credential JSONs (`*.pem`, `*.key`, `*credentials*.json`, `*service-account*.json`). `.dockerignore` additionally excludes `infra/`, `scripts/`, and `cloudbuild.yaml` from container build contexts.
- **`scan_for_secrets` (`scripts/gcp/common.sh` & `cloudbuild.yaml`):** Without any `-maxdepth` truncation (pruning `.git`, `.venv`, `.agents`, `.terraform`, `.pytest_cache`, `.ruff_cache`, `.mypy_cache`), reject any `.env` / `.env.*` (except `.env.example`), `*.tfstate`, `*.tfstate.*`, `tfplan`, `tfdestroy`, `*.pem`, `*.key`, service account JSONs, private key headers, Google API keys (`AIza...`), Google OAuth access tokens (`ya29.[0-9A-Za-z_-]{20,}`), classic GitHub PATs (`ghp_[0-9A-Za-z]{36}`), and fine-grained GitHub PATs (`github_pat_[0-9A-Za-z_]{20,}`).

### 3.2 CI/CD Supply-Chain Pinning, Zero-Trust WIF & Service-Scoped Cloud Run IAM
- **Immutable Action SHA Pinning:** Pin every `uses:` step in `.github/workflows/ci.yml` and `.github/workflows/cd.yml` to its verified 40-character commit SHA with trailing version comment:
  - `actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4`
  - `astral-sh/setup-uv@d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86 # v5`
  - `google-github-actions/auth@c200f3691d83b41bf9bbd8638997a462592937ed # v2`
  - `google-github-actions/setup-gcloud@e427ad8a34f8676edf47cf7d7925499adf3eb74f # v2`
- **Automated Supply-Chain Policy Test & Dependabot:**
  - Add `.github/dependabot.yml` covering `github-actions`, `uv`, and `docker` on a weekly schedule.
  - Enforce in `tests/test_security.py` (and `ci.yml`) that all workflow `uses:` references match `@[0-9a-f]{40}`, `ci.yml` never requests `id-token: write`, and no workflow uses `pull_request_target`.
- **Production GitHub Environment Gate:** Configure `environment: production` on `deploy-prod` in `.github/workflows/cd.yml` so repository admins can attach required reviewers or wait timers between Staging verification and Production promotion. *(Trade-off documented in ADR 002: because `build-and-attest`, `deploy-staging`, and `deploy-prod` share `vars.GCP_DEPLOY_SA` for zero-config compatibility with the live repository, `environment: production` gates job execution rather than isolating separate staging/prod GCP deployer identities.)*
- **Zero-Trust WIF `attribute_condition`:**
  - Map `attribute.workflow_ref = assertion.workflow_ref` alongside `google.subject`, `attribute.actor`, `attribute.repository`, and `attribute.ref`.
  - Enforce CEL condition in both `infra/terraform/main.tf` and `scripts/gcp/bootstrap.sh` restricting OIDC exchange strictly to `.github/workflows/cd.yml` on `main` or `v*` release tags:
    ```cel
    assertion.repository == '<OWNER/REPO>' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v')) && assertion.workflow_ref.startsWith('<OWNER/REPO>/.github/workflows/cd.yml@')
    ```
  - Update `scripts/gcp/bootstrap.sh` so re-running against an existing WIF provider executes `gcloud iam workload-identity-pools providers update-oidc` to apply the hardened attribute mapping and CEL condition idempotently.
- **Least-Privilege Service-Scoped Cloud Run Deployer IAM:**
  - Replace project-wide `roles/run.admin` on `wiki-chase-deployer` in `infra/terraform/main.tf` with project-level read-only `roles/run.viewer` plus `google_cloud_run_v2_service_iam_member` bindings granting `roles/run.admin` **strictly** on `wiki-chase-game-staging` and `wiki-chase-game` (preventing creation of rogue unmonitored Cloud Run services, jobs, or worker pools).
  - Mirror this idempotently in `scripts/gcp/bootstrap.sh`: fail fast if `gcloud projects get-iam-policy` fails, match bindings with whole-line `grep -Fxq`, grant project-level `roles/run.viewer`, and when both `wiki-chase-game-staging` and `wiki-chase-game` exist, bind service-level `roles/run.admin` on each and remove project-level `roles/run.admin` only if currently present in `EXISTING_PROJECT_IAM`.

### 3.3 Access Gate Griefing Mitigation & Zero-Log Fragment Unlock (`/#code=...`)
- **Architectural Isolation Invariant:** `src/wiki_chase/access_gate.py` MUST continue to have zero imports from any `wiki_chase.*` module (enforced by AST test), with `create_app()` in `src/wiki_chase/main.py` explicitly forwarding `allow_query_code_unlock=cfg.allow_query_code_unlock` into `AccessGateConfig`.
- **Zero-Log Fragment Unlock (`/#code=<ENCODED>`):**
  - `scripts/gcp/access-code.sh` outputs `https://<SERVICE_URL>/#code=<URL_ENCODED_CODE>` instead of `/?code=...`.
  - `src/wiki_chase/templates/access_gate.html` adds `data-gate-mode="{{ mode }}"` on `<body>` and loads `<script type="module" src="{{ asset_base }}/js/access_gate.js"></script>`.
  - Both `src/wiki_chase/static/js/access_gate.js` and `src/wiki_chase/static/js/landing.js` immediately scrub any `#code=...` fragment (including malformed percent-encodings without throwing `URIError`) from `window.location.hash` via `window.history.replaceState` so already-authenticated hosts re-opening a bookmarked `/#code=...` URL on `index.html` never leave secrets in their address bar or browser history.
  - `access_gate.js` exports `extractFragmentAccessCode(hash)` and auto-submits `POST /access/unlock` (`Content-Type: application/json`, `Accept: application/json`, `credentials: "same-origin"`, body `{"code": extractedCode}`) **only** when `document.body.dataset.gateMode === "passcode"` and `window.location.pathname === "/"` (preventing `/room/DEAD99#code=wrong` from burning an authenticated host's IP strike counter). On HTTP `200`, it navigates via `window.location.replace("/")`; on error (`401`/`429`/`503`), it surfaces the returned error message in `#access-gate-error` (`hidden = false`) and re-enables the submit button.
- **Query-String `GET /?code=...` Disabled by Default:**
  - Add `allow_query_code_unlock: bool = False` to `AccessGateConfig` and `Settings` (`WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK`).
  - Cross-site subresource `GET /?code=...` checks (`_is_allowed_magic_link_get` → `403`) continue to run first.
  - When `allow_query_code_unlock` is `False` (default), top-level `GET /?code=...` does **not** verify, record a brute-force failure, or grant a cookie; it renders `access_gate.html` with HTTP `400`, `Cache-Control: no-store`, and an explicit error message instructing the user to enter the code in the form or use a `/#code=...` unlock link.
  - When `allow_query_code_unlock` is `True`, legacy `GET /?code=...` verification and `303 /` redirect behavior continues to work.
- **Grief-Resistant Global Unlock Surge Protection (Zero Queue-Starvation):**
  - Expand `_FailureRateLimiter` default `max_keys` from `2000` to `10000`, compute `Retry-After` accurately from index `-self._max` / `-self._global_max`, and separate `ip_retry_after_seconds(key)`, `global_retry_after_seconds()`, and `has_recent_failure(key)`.
  - Per-IP / IPv6-`/64` lockout (`10` failed attempts in `300s`) remains a hard pre-check rejecting all attempts (even with the valid passcode) from that IP/`/64` with HTTP `429` + `Retry-After`.
  - Track coarse-subnet surge keys (`_normalize_surge_subnet_key`: IPv4 `/24` and native IPv6 `/48`, unwrapping IPv4-mapped IPv6 to IPv4 `/24`) in a dedicated `_surge_subnet_limiter` (`max_failures=1`, `window_seconds=config.global_failure_window_seconds`, `max_keys=10000`) plus synchronous `_in_flight_surge_subnets: set[str]` deduplication.
  - When global failures across all IPs reach `global_max_failed_attempts` (`100` in `60s`):
    - Any request whose client key (`has_recent_failure(client_key)`), coarse subnet (`_surge_subnet_limiter.has_recent_failure(surge_subnet)`), or in-flight set (`surge_subnet in _in_flight_surge_subnets`) is already marked is immediately rejected with HTTP `429` (`Retry-After: global_surge_for`) before verification—giving **at most 1 concurrent attempt and 1 wrong strike per IPv4 `/24` or IPv6 `/48` allocation**!
    - Clean `/24` or `/48` subnets (`0` recent failures, not in-flight) verify directly against the in-memory cached passcode (~2µs HMAC-SHA256, zero queue that an attacker could starve!) while holding `surge_subnet` in `_in_flight_surge_subnets`. If **valid**, the clean-subnet host or CI `smoke-test.sh` unlocks immediately (`200` / `303` + host cookie); if **invalid**, the failure is recorded in both `_unlock_limiter` and `_surge_subnet_limiter` and HTTP `429` (`Retry-After: global_surge_for`) is returned.

### 3.4 WebSocket Pre-Join Timeout, Unjoined Pool Bounds & Eviction
- **Configuration (`Settings` in `src/wiki_chase/config.py`):**
  - `ws_join_timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)`
  - `max_ws_connections_per_room: int = Field(default=28, ge=3, le=100)`
  - `max_ws_unjoined_per_room: int = Field(default=8, ge=1, le=50)`
  - `max_ws_unjoined_global: int = Field(default=24, ge=2, le=100)`
  - `max_ws_prejoin_errors: int = Field(default=3, ge=1, le=20)`
- **Active-Room Pre-Check & Separate Unjoined vs Joined Tracking (`main.py` & `ws_manager.py`):**
  - In `websocket_endpoint`, reject invalid/non-active room codes (`not code or normalize_room_code(code) != code or not room_manager.has_active_room(code)`) with `await websocket.close(code=1008)` **before** `websocket.accept()`, even when the access gate is disabled (preventing 100 bogus `/ws/FAKE001..100` connections from exhausting Cloud Run concurrency).
  - Track unjoined handshaking sockets (`_unjoined_sockets` global `OrderedDict` and per-room `OrderedDict`) separately from joined player sockets (`_connections`):
    - When a new socket arrives and unjoined capacity (`max_ws_unjoined_per_room`, `max_ws_unjoined_global`, or `joined + unjoined >= max_ws_connections_per_room` while `unjoined > 0`) is full, **evict and close (`1008`) the oldest unjoined socket** to admit the new handshake—guaranteeing idle unjoined floods can never block a 20-player room or a `4001` duplicated-tab reconnect!
    - Only if `joined_count >= max_ws_connections_per_room` (zero unjoined sockets to evict) is the incoming socket rejected with `1008` before `accept()`.
    - Once `join` succeeds, `register()` atomically promotes the socket out of `_unjoined_sockets` into `_connections` (closing any superseded duplicate-tab socket with `4001`).
- **Monotonic Pre-Join Deadline, Strike Limit & Client Reconnect Discipline (`main.py` & `app.js`):**
  - Enforce a single monotonic deadline (`join_deadline = time.monotonic() + cfg.ws_join_timeout_seconds`) across the entire pre-join loop (`remaining = join_deadline - time.monotonic()`). On timeout, send `{"type": "error", "code": "JOIN_TIMEOUT", "message": "Timed out waiting for room join."}` and close with `1008`.
  - Count **every** pre-join non-success branch—binary frames (`KeyError`), oversized messages, malformed JSON, non-object JSON, missing `type`, non-`join` messages (`NOT_JOINED`), and failed `join` `RoomError`s—toward `max_ws_prejoin_errors`, closing with `1008` once reached.
  - Update `src/wiki_chase/static/js/app.js` so WebSocket `close` events while `roomState === null` (not yet joined) do **not** enter an infinite background auto-reconnect loop, and `JOIN_TIMEOUT` does not overwrite an already-visible `#room-join-error` message.

### 3.5 FinOps Budgets, Staging Monitoring & Documentation
- **Dual-Environment Per-Service Cloud Monitoring (`infra/terraform/variables.tf` & `infra/gcp/monitoring/alert-policies.json`):**
  - Add `"wiki-chase-game-staging" = { max_instances = 1 }` alongside `"wiki-chase-game" = { max_instances = 1 }` in `var.cloud_run_services` in `infra/terraform/variables.tf`.
  - Expand `infra/gcp/monitoring/alert-policies.json` (provisioned by `scripts/gcp/bootstrap.sh`) to 7 per-service PromQL policies × 2 services (`wiki-chase-game` and `wiki-chase-game-staging` = 14 policies, matching Terraform's `for_each` `displayName`s and `userLabels.service` 1-for-1), adding **Traffic Surge Anomaly (`> 3x` baseline)** and **FinOps Billable Instance Time Surge (`> 3x` baseline)**.
  - Update `scripts/gcp/bootstrap.sh` alert provisioning to `PATCH` existing alert policies using explicit `updateMask=conditions,combiner,enabled,alertStrategy,userLabels,documentation` (appending `,notificationChannels` **only** when `GCP_ALERT_CHANNELS` is non-empty so Console/Terraform channels are never wiped).
- **Notification Channel & Cloud Billing Budget IaC (`infra/terraform/{versions,variables,monitoring}.tf`):**
  - Add optional `alert_notification_email: string = ""` to automatically provision a `google_monitoring_notification_channel` and attach it to all Cloud Monitoring alert policies alongside `var.notification_channels`.
  - Add an aliased `google.billing` provider (`user_project_override = true`, `billing_project = var.project_id`) in `versions.tf` plus optional `billing_account_id: string = ""` and integer-validated `monthly_budget_usd: number = 25` to provision `google_billing_budget.project_finops` with 50%, 90%, and 100% actual and forecasted spend alert rules.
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

- [x] All tasks in `docs/spec/009-gcp-public-repo-hardening/tasks.md` implemented and verified via TDD.
- [x] `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, `.venv/bin/pytest -v`, `bash -n deploy.sh scripts/gcp/*.sh`, and `scan_for_secrets` pass with zero errors.
- [x] Fresh-context `security-auditor` and `code-reviewer` subagent reviews completed with all Critical and Required findings reconciled and resolved.
- [x] Clean atomic commits pushed to `origin/feat/gcp-public-repo-hardening`, Pull Request opened against `main`, and remote GitHub Actions `CI` workflow verified green (`SUCCESS`).

---

## 10. Out of Scope (Deferred)

- Global External Application Load Balancer + Cloud Armor + Cloud CDN edge layer (V2 backlog).
- Multi-instance Redis/Memorystore distributed rate limiting and WebSocket pub/sub (V2 backlog).
- Google Identity-Aware Proxy (IAP) or OAuth user authentication.
