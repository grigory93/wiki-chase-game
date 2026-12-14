# Tasks: Isolated Passcode Access Gate & Secret Manager Integration

**Plan:** [docs/spec/004-passcode-access-gate/plan.md](./plan.md)  
**Spec:** [docs/spec/004-passcode-access-gate/SPEC.md](./SPEC.md)

---

## Phase 1: Specification & Adversarial Design Review

### Task 1: Commit Intent, Spec, Plan, and Task Breakdown + Doubt-Driven Review
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `docs/intent/passcode-access-gate.md`, `docs/spec/004-passcode-access-gate/{SPEC.md,plan.md,tasks.md}`, and `docs/spec/README.md` created and committed.
  - [x] Fresh-context adversarial doubt-driven review run against the access gate interface & security contract; any actionable findings folded into the spec/plan before coding.
- **Verification:** Adversarial review reconciled; git commit clean.

---

## Phase 2: Isolated Security Layer & Tests

### Task 2: Implement Isolated `access_gate.py`, `access_gate.html`, and Minimal App Hook
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `src/wiki_chase/access_gate.py` implements `AccessPolicy` protocol, `PasscodeAccessPolicy`, `AccessGateConfig`, secret file reader (30s TTL cache, stripped), HMAC-SHA256 signed host & room cookies, brute-force IP rate limiting, and `install_access_gate(...)` — with ZERO imports from game logic modules.
  - [x] `src/wiki_chase/templates/access_gate.html` renders a clean CSP-safe branded passcode gate and room-not-found view.
  - [x] `src/wiki_chase/config.py` adds optional `access_code`, `access_code_file`, `access_cookie_ttl_seconds`, `room_access_cookie_ttl_seconds`.
  - [x] `src/wiki_chase/room_manager.py` adds 2-line `has_room(code: str) -> bool`.
  - [x] `src/wiki_chase/main.py` hooks `install_access_gate(...)` in one call and preserves explicit `Cache-Control: no-store` in `security_headers_middleware`.
- **Verification:** `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, `.venv/bin/pytest -v` (all 48 existing tests pass).
- **Files:** `src/wiki_chase/access_gate.py`, `src/wiki_chase/templates/access_gate.html`, `src/wiki_chase/config.py`, `src/wiki_chase/room_manager.py`, `src/wiki_chase/main.py`

### Task 3: Add `tests/test_access_gate.py` + Adversarial Implementation Review
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] Full unit & integration test coverage for disabled mode, blocked routes (`401`), invalid room (`404`), `/?code=...` redirect stripping query param, `POST /access/unlock` (form & JSON), `HttpOnly`/`SameSite`/`Secure` cookie flags, rate limiting (`429`), passcode rotation invalidating old cookies, secret file hot-reload, valid `/room/<CODE>` guest bypass + `/api/wiki/*` access + blocked `/` & `POST /api/rooms`, and unblocked `/health`.
  - [x] Fresh-context adversarial security review run on `access_gate.py` + `main.py` diff; all actionable findings resolved.
- **Verification:** `.venv/bin/pytest -v` and `.venv/bin/ruff check src tests` pass; atomic commit.
- **Files:** `tests/test_access_gate.py` (and any fixes in `src/wiki_chase/access_gate.py`)

### Checkpoint 1 (After Tasks 2–3)
- [x] All unit & security tests pass (48 existing + all new access-gate tests).
- [x] `ruff check`, `ruff format --check`, and `pip-audit` pass.

---

## Phase 3: GCP Secret Manager Tooling, CI/CD & Docs

### Task 4: Add `scripts/gcp/access-code.sh` and Wire Secret Manager into GCP Scripts
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `scripts/gcp/access-code.sh` supports `show`, `set <CODE>`, and `rotate` (prints ready-to-share Staging/Prod `/?code=...` links).
  - [x] `scripts/gcp/bootstrap.sh` enables `secretmanager.googleapis.com`, idempotently creates `wiki-chase-access-code` (with initial random secret version if empty), and grants `roles/secretmanager.secretAccessor` scoped strictly to that secret for `wiki-chase-runtime` and `wiki-chase-deployer`.
  - [x] `scripts/gcp/deploy-env.sh` mounts `/run/secrets/access-code/code=wiki-chase-access-code:latest` and sets `WIKI_CHASE_ACCESS_CODE_FILE=/run/secrets/access-code/code`.
  - [x] `scripts/gcp/smoke-test.sh` verifies blocked-by-default unauthenticated access (`401`/`404`), passcode unlock (`303` + `HttpOnly` cookie), unlocked gameplay/WS flow, AND frictionless guest `/room/<CODE>` invite access.
- **Verification:** `bash -n deploy.sh scripts/gcp/*.sh` and `scan_for_secrets` pass; atomic commit.
- **Files:** `scripts/gcp/access-code.sh`, `scripts/gcp/bootstrap.sh`, `scripts/gcp/deploy-env.sh`, `scripts/gcp/smoke-test.sh`

### Task 5: Update GitHub Actions CD, Terraform IaC, Runbook, and README
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `.github/workflows/cd.yml` reads `wiki-chase-access-code` via `gcloud secrets versions access latest`, masks it with `::add-mask::`, and passes it to `smoke-test.sh` for both Staging and Production.
  - [x] `infra/terraform/main.tf` mirrors `secretmanager.googleapis.com`, `google_secret_manager_secret`, secret-scoped IAM, and Cloud Run secret volume mount.
  - [x] `docs/runbooks/gcp-deployment-and-operations.md` and `README.md` document passcode access, rotation, and recovery.
- **Verification:** YAML validation, secret scan, atomic commit.
- **Files:** `.github/workflows/cd.yml`, `infra/terraform/main.tf`, `docs/runbooks/gcp-deployment-and-operations.md`, `README.md`

---

## Phase 4: Live GCP Secret Provisioning, Cloud Run Redeploy & End-to-End Verification

### Task 6: Bootstrap Secret Manager & Verify `access-code.sh` Live
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `scripts/gcp/bootstrap.sh` enables `secretmanager.googleapis.com`, creates `wiki-chase-access-code` with initial strong passcode, and grants secret-scoped `roles/secretmanager.secretAccessor`.
  - [x] `scripts/gcp/access-code.sh show` succeeds cleanly.
- **Verification:** `gcloud secrets describe wiki-chase-access-code` & IAM policy check.

### Task 7: Verified Cloud Build, Staging Redeploy & Production BinAuthz Redeploy
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] Verified Cloud Build succeeds (SLSA Level 3 + SPDX 2.3 SBOM).
  - [x] Staging (`wiki-chase-game-staging`) redeployed with Secret Manager mount and passes upgraded `smoke-test.sh` (unauthenticated blocked + unlocked host + frictionless guest room invite).
  - [x] Production (`wiki-chase-game`) redeployed with `--binary-authorization=default` + Secret Manager mount and passes upgraded `smoke-test.sh` + Cloud Logging zero-error check.
- **Verification:** Live `smoke-test.sh` on both Staging and Production; `gcloud logging read`.

### Task 8: Finalize Spec Status, Push `feat/gcp-ship-deploy` & Verify Green CI
- **Status:** `[x]`
- **Acceptance criteria:**
  - [x] `docs/spec/004-passcode-access-gate/{SPEC.md,tasks.md}` and `docs/spec/README.md` marked implemented.
  - [x] `feat/gcp-ship-deploy` pushed to `origin` with `docs/BACKLOG.md` and `docs/TOOLS.md` untouched.
  - [x] GitHub Actions CI run on `feat/gcp-ship-deploy` completes with `success`.
- **Verification:** `gh run watch --exit-status`, `git status -sb`.
