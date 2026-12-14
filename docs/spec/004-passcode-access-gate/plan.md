# Implementation Plan: Isolated Passcode Access Gate & Secret Manager Integration

**Source Spec:** [docs/spec/004-passcode-access-gate/SPEC.md](./SPEC.md)  
**Confirmed Intent:** [docs/intent/passcode-access-gate.md](../../intent/passcode-access-gate.md)  
**Branch:** `feat/gcp-ship-deploy`

---

## 1. Overview

Build a strictly isolated passcode access gate (`src/wiki_chase/access_gate.py`) wired into FastAPI via a single `install_access_gate(...)` hook, back it with GCP Secret Manager (`wiki-chase-access-code`) mounted as a read-only Cloud Run secret volume so rotations take effect without rebuilds, add a simple `scripts/gcp/access-code.sh` operator script, redeploy Staging and Production through the verified Cloud Build + Binary Authorization pipeline, and verify every security and frictionless-invite behavior live.

---

## 2. Architecture Decisions

1. **Single-Hook Isolation (`access_gate.py`):** All policy evaluation, cookie signing/verification, secret file caching, brute-force rate limiting, and `/access/unlock` route registration live in `src/wiki_chase/access_gate.py`. It accepts a `room_exists: Callable[[str], bool]` callback instead of importing `RoomManager`, guaranteeing zero coupling to game modules.
2. **Passcode-Derived HMAC Keys:** Host (`wiki_chase_access`) and room (`wiki_chase_room_access`) cookies are signed with domain-separated HMAC-SHA256 keys derived from the active passcode. Rotating the passcode in GCP Secret Manager immediately invalidates all outstanding cookies without external state.
3. **Cloud Run Secret Manager Volume Mount (`:latest`):** Mounting `wiki-chase-access-code:latest` at `/run/secrets/access-code/code` (instead of baking at startup via env var) lets Cloud Run refresh rotated secret versions live, read by `access_gate.py` with a short TTL cache (30s) and `strip()`.
4. **Middleware Layering:** Register `install_access_gate` **before** `security_headers_middleware` (Starlette LIFO ensures `security_headers_middleware` runs outermost, adding strict CSP/HSTS/X-Frame-Options to every `401`/`404`/`303` gate response, while preserving explicit `Cache-Control: no-store`).

---

## 3. Dependency Graph & Phases

```text
Phase 1: Spec, Plan & Adversarial Doubt Review
  └── docs/intent/passcode-access-gate.md + docs/spec/004-passcode-access-gate/*
        │
        ▼ (Fresh-context adversarial security review of contract)
Phase 2: Isolated Security Layer + Tests (TDD)
  ├── Task 2: access_gate.py + access_gate.html + config.py + room_manager.has_room + main.py hook
  └── Task 3: tests/test_access_gate.py + adversarial review of implementation
        │
        ▼
Phase 3: GCP Secret Manager Tooling, CI/CD & Docs
  ├── Task 4: scripts/gcp/access-code.sh + bootstrap.sh + deploy-env.sh + smoke-test.sh
  └── Task 5: .github/workflows/cd.yml + infra/terraform/main.tf + runbook & README updates
        │
        ▼
Phase 4: Live GCP Bootstrap, Verified Build, Staging & Prod Deploy + Final Verification
  ├── Task 6: Bootstrap Secret Manager secret + IAM + initial random passcode
  ├── Task 7: Verified Cloud Build + SBOM → Staging deploy + access-gate smoke test → Prod BinAuthz deploy + smoke test
  └── Task 8: Push feat/gcp-ship-deploy + verify GitHub Actions CI green
```

---

## 4. Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Room guest blocked from picking Wikipedia articles during `PAGE_PICK` | High — breaks gameplay for invited players | `GET /room/<VALID_CODE>` issues a short-lived signed `wiki_chase_room_access` cookie scoped to `<CODE>`; `/api/wiki/*` accepts it while `room_exists(<CODE>)` is True. |
| `security_headers_middleware` overwrites `Cache-Control: no-store` on `/?code=...` redirects | Medium — proxy/browser might cache unlock redirect | Preserve existing `Cache-Control` header in `security_headers_middleware` when already set by a downstream response. |
| Secret file trailing newline in Secret Manager breaks `compare_digest` | High — valid passcode rejected | Strip leading/trailing whitespace (`raw.strip()`) on secret file load and on `access-code.sh set`. |
| GitHub Actions `cd.yml` smoke test needs passcode to test unlocked paths | Medium — CD smoke test fails if passcode unavailable | Grant `wiki-chase-deployer` `roles/secretmanager.secretAccessor` strictly on `wiki-chase-access-code` so CD can fetch it safely in memory during smoke test without printing it (`::add-mask::`). |
| Unauthenticated `/health` accidentally blocked by gate | High — Cloud Run probes & uptime checks fail | Explicitly allowlist `/health`, `/healthz`, `/favicon.ico`, `/assets/*`, `/static/*` before any cookie check, and assert in unit + live smoke tests. |
