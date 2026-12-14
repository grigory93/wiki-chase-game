# Spec: Isolated Passcode Access Gate & Secret Manager Integration — V1

**Iteration:** `004-passcode-access-gate`  
**Status:** approved (in implementation)  
**Confirmed Intent:** [docs/intent/passcode-access-gate.md](../../intent/passcode-access-gate.md)  
**Base Specs:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md), [003-gcp-cicd-deploy/SPEC.md](../003-gcp-cicd-deploy/SPEC.md)  
**Branch:** `feat/gcp-ship-deploy`

---

## 1. Objective

Add a minimal, **architecturally isolated** passcode access gate so the publicly deployed Cloud Run services (`wiki-chase-game` and `wiki-chase-game-staging`) are protected from arbitrary/uninvited internet access while keeping joining a hosted room completely frictionless via `/room/<CODE>` invite links.

### Strict Minimal Scope
- Only passcode protection and its GCP Secret Manager wiring are in scope.
- Zero changes to game rules, lobby, WebSocket gameplay protocol, sanitization, trace rendering, or awards.
- The entire security layer must live behind a single pluggable boundary (`src/wiki_chase/access_gate.py`) with **zero imports from game modules** so it can be cleanly removed or replaced with SSO/IAP/multi-code auth later.

---

## 2. Interface & Security Contract (`api-and-interface-design`)

### 2.1 Configuration Boundary (`Settings`)
Additive optional fields on `Settings` (`env_prefix="WIKI_CHASE_"`):
- `access_code: str = ""` — direct passcode (optional; convenient for tests or env injection)
- `access_code_file: str = ""` — path to a mounted secret file (used on Cloud Run with Secret Manager volume mount `/run/secrets/access-code/code` so secret rotations take effect automatically without rebuilding)
- `access_cookie_ttl_seconds: int = 2592000` (30 days) — signed host cookie lifetime
- `room_access_cookie_ttl_seconds: int = 14400` (4 hours) — signed room-scoped cookie lifetime

When both `access_code` and `access_code_file` resolve to empty/whitespace, the gate is **disabled** (local dev & existing unit tests remain 100% open and unaffected).

### 2.2 Isolated Module Interface (`src/wiki_chase/access_gate.py`)
```python
class AccessDecision(Enum):
    ALLOW = "allow"
    ALLOW_WITH_ROOM_GRANT = "allow_with_room_grant"
    DENY_HTML_GATE = "deny_html_gate"
    DENY_API = "deny_api"
    DENY_ROOM_NOT_FOUND = "deny_room_not_found"

class AccessPolicy(Protocol):
    def is_enabled(self) -> bool: ...
    def evaluate(self, request: Request) -> AccessDecision: ...

def install_access_gate(
    app: FastAPI,
    *,
    config: AccessGateConfig,
    templates: Jinja2Templates,
    asset_base: str,
    room_exists: Callable[[str], bool],
) -> None: ...
```
- `access_gate.py` imports **only** standard library + FastAPI/Starlette types — **zero** imports from `room_manager`, `ws_manager`, `wiki_client`, `models`, or `awards`.
- Removing or replacing the security layer requires removing only the single `install_access_gate(...)` call in `src/wiki_chase/main.py` and deleting `access_gate.py` + `access_gate.html`.

### 2.3 Route Access Matrix (When Enabled)

| Route | Unauthenticated | Valid Host Cookie | Valid Room Invite Cookie (Active Room) |
| :--- | :--- | :--- | :--- |
| `GET /health`, `GET /healthz`, `GET /favicon.ico` | **200 Allow** | **200 Allow** | **200 Allow** |
| `GET /assets/*`, `GET /static/*` | **200 Allow** | **200 Allow** | **200 Allow** |
| `GET /` (no `?code`) | **401 HTML Gate** (`access_gate.html`, `Cache-Control: no-store`) | **200 Allow** (`index.html`) | **401 HTML Gate** (room guests cannot host) |
| `GET /?code=<CODE>` | Valid → **303 `/` + Host Cookie** (`no-store`); Invalid → **401 HTML Gate**; Rate-limited → **429** | Valid → **303 `/` + refreshed Cookie** | Same as unauthenticated |
| `POST /access/unlock` | Form (`code=...`) or JSON (`{"code": "..."}`): Valid → **303 `/`** (form) or **200 JSON** + Host Cookie; Invalid → **401**; Rate-limited → **429** | Same | Same |
| `POST /api/rooms` | **401 JSON** (`ACCESS_REQUIRED`) | **201 Allow** | **401 JSON** (`ACCESS_REQUIRED`) |
| `GET /api/wiki/search`, `GET /api/wiki/random` | **401 JSON** (`ACCESS_REQUIRED`) | **200 Allow** | **200 Allow** (only while the granted `room_code` still exists) |
| `GET /room/<CODE>` (existing room) | **200 Allow** + sets signed `HttpOnly` room cookie scoped to `<CODE>` | **200 Allow** | **200 Allow** |
| `GET /room/<BOGUS>` (non-existent room) | **404 HTML** (branded Room Not Found + link to unlock, NO cookie granted) | **200 Allow** (existing room error UX) | **404 HTML** (NO new cookie granted) |
| `WS /ws/<CODE>` | Existing `room_manager.join_room` rejects non-existent codes with `ROOM_NOT_FOUND`; valid live room codes allow join | Allow | Allow |

### 2.4 Cryptographic & Security Requirements (Reconciled via Adversarial Review)
- **Constant-time Unicode-safe comparison:** Compare passcodes via `hmac.compare_digest(sha256(submitted), sha256(active))` — safe for arbitrary Unicode input and leaks zero length information.
- **Host cookie (`wiki_chase_access`):** Signed with HMAC-SHA256 key derived from the active passcode (`HMAC-SHA256(active_passcode, "wiki-chase-access-cookie-v1")`). Rotating the passcode in GCP Secret Manager immediately invalidates all prior host cookies.
- **Room-scoped guest cookie (`wiki_chase_room_access`):** Signed with a **per-process 256-bit CSPRNG key** (`secrets.token_bytes(32)`) — mathematically preventing offline brute-force of `active_passcode` from a guest cookie, and keeping active in-flight matches uninterrupted if the host rotates the passcode mid-game. Stores up to 3 active room codes (`code1,code2`) to support multi-tab workflows, and authorizes `/api/wiki/*` ONLY while at least one granted room satisfies `has_active_room(code)` (`phase != ENDED`).
- **Fail-closed secret file loading:** Distinct from unconfigured local dev (both `access_code` and `access_code_file` empty -> gate disabled), if `access_code_file` is configured, the gate is ALWAYS enabled. Secret file reads run off the event loop (`asyncio.to_thread`) under an `asyncio.Lock` (single-flight) with a 30s TTL cache and a rate-limited refresh (at most once per 2s) on passcode mismatch. If the secret file cannot be read or is empty: keep last-known-good secret with a warning, or fail **closed** (`503 ACCESS_GATE_UNAVAILABLE`) if never loaded.
- **Default-deny & boundary hardening:**
  - Any route/method not explicitly allowlisted is denied by default (`401` JSON for `/api/*`, `401` HTML gate otherwise).
  - Static allowlist (`/assets/*`, `/static/*`) rejects `..` path traversal segments.
  - `POST /access/unlock` streams the body with a strict **4 KiB** cap (`413` if exceeded), parses `application/x-www-form-urlencoded` (no `python-multipart` needed) or `application/json` (strict type checks), and validates `Origin` / `Sec-Fetch-Site` against `Host` to prevent cross-site lockout DoS.
  - Per-IP brute-force rate limiting normalizes IPv6 addresses to `/64`, checks lockout **before** verification (returning `429` + `Retry-After` in matching HTML/JSON format), preserves locked-out entries against LRU eviction, includes a global failure cap, and throttles `/room/<BOGUS>` `404` enumeration.
  - WebSocket `/ws/<CODE>` rejects non-existent/ended rooms **before `websocket.accept()`** when the gate is enabled to prevent concurrency-cap DoS.
- **Cookie & caching attributes:** `HttpOnly=True`, `SameSite="lax"`, `Path="/"`, explicit `max_age`, `Secure=True` when `request.url.scheme == "https"` or `x-forwarded-proto` first hop is `https`. Gate/unlock responses set `Cache-Control: no-store` and `Vary: Cookie` (preserved by `security_headers_middleware`). `401` API responses include `WWW-Authenticate: Passcode realm="Wiki Chase"`.
- **Magic-link trade-off (`GET /?code=...`):** Supported for least-friction ad-hoc host sharing (`303 /` with `no-store` and `Referrer-Policy: no-referrer`); documented trade-off that query strings may appear in Cloud Run GFE request logs, mitigated by preferring `POST /access/unlock` for automation and rotating instantly via `scripts/gcp/access-code.sh rotate` if ever leaked.
- **Strict CSP preserved:** `access_gate.html` handles both the passcode prompt and `404` Room Not Found view using only existing `styles.css` classes (zero inline `style=`, zero inline `<script>`, Jinja2 auto-escaped).

---

## 3. GCP Secret Manager & Operational Tooling

- **API:** Enable `secretmanager.googleapis.com` in `wiki-2-teams-game`.
- **Secret:** `wiki-chase-access-code` (regional or automatic replication).
- **Least-Privilege IAM:** Grant `roles/secretmanager.secretAccessor` to `wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com` **scoped strictly to the `wiki-chase-access-code` secret** (never project-wide).
- **Cloud Run Mount:** Mount `wiki-chase-access-code:latest` as a read-only secret volume (`/run/secrets/access-code/code`) on both `wiki-chase-game-staging` and `wiki-chase-game` and set `WIKI_CHASE_ACCESS_CODE_FILE=/run/secrets/access-code/code` so secret rotations propagate without rebuilding containers.
- **Helper CLI (`scripts/gcp/access-code.sh`):**
  - `show` — prints current passcode from Secret Manager + ready-to-paste Staging & Production `/?code=...` unlock links.
  - `set <CODE>` — adds a new Secret Manager version with `<CODE>` (validates minimum length >= 8 chars).
  - `rotate` — generates a clean random passcode and stores a new Secret Manager version, printing the new value and unlock links.
- **Smoke Test Upgrade (`scripts/gcp/smoke-test.sh`):**
  - When `WIKI_CHASE_ACCESS_CODE` is provided (or auto-read in CD/local smoke runs), verifies:
    1. `GET /health` → `200 ok` (unauthenticated)
    2. Unauthenticated `GET /` → `401` (gate active), `POST /api/rooms` → `401`, `GET /api/wiki/search` → `401`, `GET /room/NOPE99` → `404`
    3. Unlock via `GET /?code=...` → `303 /` + `Set-Cookie: wiki_chase_access=...` (HttpOnly)
    4. Unlocked `GET /`, static asset, `POST /api/rooms` → `201`, `GET /api/wiki/search` → `200`, `WSS /ws/<ROOM_CODE>` → join verified
    5. Fresh unauthenticated guest opening `GET /room/<ROOM_CODE>` → `200` + `wiki_chase_room_access` cookie → can call `GET /api/wiki/search` (`200`) but is STILL blocked (`401`) on `POST /api/rooms` and `GET /`!

---

## 4. Commands

```bash
# Local quality checks
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/pytest -v
bash -n deploy.sh scripts/gcp/*.sh

# Manage Secret Manager passcode
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh show
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh rotate
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh set "<passphrase>"
```

---

## 5. Project Structure

```text
src/wiki_chase/
├── access_gate.py                  # Self-contained, zero-game-dependency access gate module
├── config.py                       # Additive optional access gate settings
├── main.py                         # Single install_access_gate(...) hook + no-store header preservation
├── room_manager.py                 # Additive 2-line has_room(code) predicate
└── templates/access_gate.html      # Minimal CSP-safe branded passcode prompt & room-not-found view
tests/
└── test_access_gate.py             # Comprehensive unit, security, cookie, rotation, and room-invite tests
scripts/gcp/
├── access-code.sh                  # Show / set / rotate GCP Secret Manager passcode + print magic links
├── bootstrap.sh                    # Add secretmanager API, secret creation, secret-scoped IAM
├── deploy-env.sh                   # Mount Secret Manager volume + WIKI_CHASE_ACCESS_CODE_FILE
└── smoke-test.sh                   # Verify blocked-by-default, unlock flow, and frictionless room invite
infra/terraform/main.tf             # Mirror Secret Manager resource, secret-scoped IAM, and Cloud Run volume mount
.github/workflows/cd.yml            # Pass secret-backed smoke test verification on Staging & Prod
docs/runbooks/gcp-deployment-and-operations.md  # Document passcode show/set/rotate & incident rotation
```

---

## 6. Boundaries

- **Always do:** Keep `access_gate.py` strictly decoupled from game logic; use constant-time comparisons; enforce secret-scoped IAM; test both enabled and disabled gate modes; keep existing 48 tests passing.
- **Ask first:** Changing auth model to OAuth/IAP, deleting Secret Manager secrets, or relaxing CSP headers.
- **Never do:** Hardcode or commit the actual passcode, log submitted passcodes, grant project-wide `secretAccessor`, or touch unrelated `docs/BACKLOG.md` / `docs/TOOLS.md`.

---

## 7. Success Criteria

- [ ] Isolated `src/wiki_chase/access_gate.py` + `access_gate.html` implemented with zero imports from game logic modules and wired via one `install_access_gate(...)` call.
- [ ] Adversarial doubt-driven review completed and reconciled before implementation and before deployment.
- [ ] Comprehensive `tests/test_access_gate.py` covers: disabled mode, blocked `/`, `POST /api/rooms`, `/api/wiki/*`, `GET /?code=...` redirect & cookie flags, `POST /access/unlock` form & JSON, wrong code & brute-force rate limit (`429`), passcode rotation invalidating cookies, valid `/room/<CODE>` guest bypass & `/api/wiki/*` access, invalid `/room/BOGUS` `404` with no grant, and `/health` always open.
- [ ] GCP Secret Manager (`wiki-chase-access-code`) bootstrapped with secret-scoped `roles/secretmanager.secretAccessor` on `wiki-chase-runtime`, and `scripts/gcp/access-code.sh` verified live.
- [ ] Both Staging (`wiki-chase-game-staging`) and Production (`wiki-chase-game`) redeployed via verified Cloud Build (`SLSA Level 3`, `SPDX 2.3 SBOM`, `Binary Authorization` on Prod) and passing the upgraded end-to-end access-gate + WebSocket `smoke-test.sh`.
- [ ] `feat/gcp-ship-deploy` pushed and GitHub Actions CI passes green.

---

## 8. Out of Scope (Deferred)

- Google Sign-In / OAuth / IAP / email allowlists
- Multi-code or per-friend revocable invite management UI
- User accounts, profiles, or database persistence
- Custom domain / Cloud Armor WAF
