# Implementation Tasks: Wiki Chase — V1

**Source Plan:** [plan.md](./plan.md) · **Source Spec:** [SPEC.md](./SPEC.md)

---

## Phase 1: Foundation & Contracts

- [x] **Task 1: Project Dependencies, Configuration & Domain Models**
  - **Description:** Configure `pyproject.toml` with runtime/dev dependencies (`fastapi`, `uvicorn[standard]`, `httpx`, `beautifulsoup4`, `lxml`, `pydantic`, `pydantic-settings`, `jinja2`, `pytest`, `pytest-asyncio`, `ruff`, `pip-audit`), sync lockfile via `uv`, and create `config.py` and typed Pydantic models in `models.py` (room phases, teams, players, trace nodes/events, awards, WS envelopes).
  - **Acceptance:** `uv sync` succeeds cleanly; `models.py` covers all V1 state machine phases (`LOBBY`, `TEAM_ASSIGNMENT`, `PAGE_PICK`, `COUNTDOWN`, `RACING`, `WINNER_DECLARED`, `FINISHED_CONTINUE`, `REVEAL`, `ENDED`) and trace structures; unit tests validate model constraints and defaults.
  - **Verify:** `uv run pytest tests/test_models.py` and `uv run ruff check src tests`.
  - **Dependencies:** None.
  - **Files:** `pyproject.toml`, `src/wiki_chase/__init__.py`, `src/wiki_chase/config.py`, `src/wiki_chase/models.py`, `tests/test_models.py`.

## Phase 2: Wikipedia Content Pipeline (TDD)

- [x] **Task 2: HTML Sanitizer, Server-Side Opponent Redactor & Match Point Check**
  - **Description:** Implement `wiki_sanitizer.py` using `BeautifulSoup` + `lxml` to strip unsafe tags/attributes, Wikipedia chrome, navboxes, categories, references/external links, red links, and non-article namespaces; rewrite valid `ns=0` links with `data-link-id` and `link_map`; produce server-redacted opponent HTML (redacting title, infobox headers, lead bolded subject, all blue links, and replacing images with neutral blurred placeholders stripping URLs/filenames/alt/captions); implement redirect-aware Match Point check.
  - **Acceptance:** Unit tests verify XSS stripping, allowed vs. excluded links, zero leakage of title/bolded lead/links/image URLs/filenames/alt/captions in opponent HTML, and accurate Match Point detection including redirect aliases.
  - **Verify:** `uv run pytest tests/test_wiki_sanitizer.py`.
  - **Dependencies:** Task 1.
  - **Files:** `src/wiki_chase/wiki_sanitizer.py`, `tests/test_wiki_sanitizer.py`.

- [x] **Task 3: Async MediaWiki Client, Eligibility Validator & LRU Cache**
  - **Description:** Implement `wiki_client.py` with allowlisted `https://en.wikipedia.org/w/api.php` endpoint, compliant `User-Agent`, bounded LRU+TTL cache, OpenSearch autocomplete, canonical redirect resolution, unified eligibility validation (non-disambiguation + incoming links + outgoing body links), batched random article picker, and upfront Target redirect-alias fetcher. Create deterministic `FakeWikiClient` in `tests/fakes.py`.
  - **Acceptance:** Mocked transport tests verify caching, redirect canonicalization, eligibility rejection (missing, disambiguation, low incoming/outgoing links), random picker, redirect alias lookup, and clean error propagation on upstream failure.
  - **Verify:** `uv run pytest tests/test_wiki_client.py`.
  - **Dependencies:** Task 2.
  - **Files:** `src/wiki_chase/wiki_client.py`, `tests/fakes.py`, `tests/test_wiki_client.py`.

### Checkpoint 1: Content Pipeline Verified
- [x] `uv run pytest tests/test_models.py tests/test_wiki_sanitizer.py tests/test_wiki_client.py` passes cleanly and `ruff check` passes.

## Phase 3: Game Engine, Awards & Real-Time API (TDD)

- [x] **Task 4: Deterministic Post-Game Awards Engine**
  - **Description:** Implement `awards.py` computing the 3 V1 awards (`Winner`, `Biggest Rabbit Hole` as longest abandoned branch depth, `Most Detours` as highest rollback count) with clean tie handling and omission when no rollbacks occurred.
  - **Acceptance:** Unit tests cover single-winner, runner-up finished, unfinished timeout, ties, and zero-rollback edge cases.
  - **Verify:** `uv run pytest tests/test_awards.py`.
  - **Dependencies:** Task 1.
  - **Files:** `src/wiki_chase/awards.py`, `tests/test_awards.py`.

- [x] **Task 5: In-Memory Room Engine, Trace Tree, Rollback & Alerts**
  - **Description:** Implement `room_manager.py` governing the full 2-Team and Solo state machines, no-late-join enforcement, random balanced team split & reshuffle, secret picks + 50/50 coin flip, server-authoritative `link_id`-only navigation, 1-step & direct ancestor rollback with dead-end preservation, anti-misfire drama alerts (`Move!`, `Rollback!`, `Paths Crossed!` excluding Start & once per canonical title, `Match Point!` opponent-only), per-team elapsed timers, Host disconnect → `ENDED`, non-Host Driver disconnect failover, Driver explicit handoff, runner-up Continue/Reveal, and idle-room TTL eviction.
  - **Acceptance:** Comprehensive unit tests verify every state transition, single-path rejection, rollback dead-end tree integrity, alert anti-misfire rules, disconnect handling, and Solo mode.
  - **Verify:** `uv run pytest tests/test_room_manager.py`.
  - **Dependencies:** Tasks 3, 4.
  - **Files:** `src/wiki_chase/room_manager.py`, `tests/test_room_manager.py`.

- [x] **Task 6: FastAPI HTTP Routes, WebSocket Manager, Security Headers & E2E Tests**
  - **Description:** Implement `ws_manager.py` (per-recipient state projection ensuring zero opponent title/pick/link leaks over WS, scroll relay, reconnect resync) and `main.py` (lifespan, CSP & security headers middleware, HTTP endpoints, WebSocket `/ws/{room_code}`, consistent structured error envelopes). Write integration & security tests covering full 2-team and Solo WebSocket games, forged target rejection, stale-node rejection, XSS/header checks, and zero-leak wire payload assertions.
  - **Acceptance:** Full FastAPI TestClient WebSocket tests pass for 2-team race, Solo mode, host disconnect, driver failover, obfuscated opponent wire payloads, and security headers.
  - **Verify:** `uv run pytest tests/test_api_and_ws.py tests/test_security.py`.
  - **Dependencies:** Task 5.
  - **Files:** `src/wiki_chase/ws_manager.py`, `src/wiki_chase/main.py`, `tests/test_api_and_ws.py`, `tests/test_security.py`.

### Checkpoint 2: Backend Complete & Verified
- [x] Full backend test suite (`uv run pytest`) and `uv run ruff check` pass with zero errors.

## Phase 4: Frontend Split-Screen UI & Visualization

- [x] **Task 7: Editorial Design System, Landing Page & Room Shell Templates**
  - **Description:** Build `templates/index.html`, `templates/room.html`, and `static/css/styles.css` implementing the clean Wikipedia-inspired editorial layout: Create/Join flow, Lobby & Team Assignment view, Secret Page Pick with autocomplete & Random, Countdown overlay, 50/50 desktop split-screen (`>=1024px`) with HUD, per-team timers, blurred redacted pills/placeholders, non-blocking drama alerts, post-game Reveal screen, and mandatory Wikipedia CC BY-SA 4.0 attribution footer.
  - **Acceptance:** Clean semantic HTML with WCAG AA contrast, keyboard focus states, icons+labels (never color alone), and zero inline styles or raw hex clutter.
  - **Verify:** Server renders `/` and `/room/{code}` with HTTP 200 and clean markup.
  - **Dependencies:** Task 6.
  - **Files:** `src/wiki_chase/templates/index.html`, `src/wiki_chase/templates/room.html`, `src/wiki_chase/static/css/styles.css`.

- [x] **Task 8: Modular Frontend JS (`app.js`, `race.js`, `trace.js`)**
  - **Description:** Implement per-tab `sessionStorage` `client_token`, WebSocket client with exponential-backoff reconnect, phase state router, per-team live elapsed timers, interactive link clicking (`link_id` only), 1-step Back & breadcrumb ancestor rollback, Driver handoff UI, throttled scroll mirroring, click-flash animations, drama alert toasts, live SVG dual-trace minimap (labeled own tree + `?` opponent tree with dimmed dead-end branches), and unblurred side-by-side post-game tree + 3 awards + Wikipedia links.
  - **Acceptance:** Two separate windows in the same browser play a complete 2-team match end-to-end with zero console errors, verified obfuscation, rollback tree updates, and live alerts.
  - **Verify:** Live local server run + real browser verification across 2 windows + Solo mode check.
  - **Dependencies:** Task 7.
  - **Files:** `src/wiki_chase/static/js/app.js`, `src/wiki_chase/static/js/race.js`, `src/wiki_chase/static/js/trace.js`.

### Checkpoint 3: End-to-End Local App Verified
- [x] Live local server (`uv run uvicorn wiki_chase.main:app --port 8000`) tested with real browser windows covering Lobby, Team Split, Secret Pick, Coin Flip, Split-Screen Race, Obfuscation, Rollback, Drama Alerts, Win + Continue, and Reveal.

## Phase 5: GCP Cloud Run Packaging, CI/CD & Final Audits

- [x] **Task 9: GCP Cloud Run Container, Deploy Script & GitHub Actions CI**
  - **Description:** Create slim non-root `Dockerfile`, `.dockerignore`, `.env.example`, `deploy.sh` (Cloud Run `max-instances=1`, `min-instances=0`, `concurrency=100`, `timeout=3600`, rollback guide), `.github/workflows/ci.yml` (ruff lint/format, pytest, dependency audit, Docker build), and update `README.md` with full local dev & GCP deploy instructions.
  - **Acceptance:** `docker build` succeeds cleanly (if Docker daemon is running) or Dockerfile & CI workflow validated cleanly; all CI quality commands pass locally.
  - **Verify:** `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pytest`, `uv run pip-audit`, and Docker build check.
  - **Dependencies:** Task 8.
  - **Files:** `Dockerfile`, `.dockerignore`, `.env.example`, `deploy.sh`, `.github/workflows/ci.yml`, `README.md`.

- [x] **Task 10: Specialist Agent Audits (`code-reviewer`, `test-engineer`, `security-auditor`) & Simplification Pass**
  - **Description:** Invoke `code-reviewer`, `test-engineer`, and `security-auditor` subagents to independently audit the codebase against `SPEC.md` and security/quality standards; apply all Critical/Required fixes and a focused code-simplification pass; re-verify all tests, linters, and live app execution.
  - **Acceptance:** All Critical and Required findings resolved; full test suite, linter, formatter, and live verification pass cleanly; `docs/spec/README.md` and `tasks.md` updated.
  - **Verify:** Final `uv run ruff check`, `uv run ruff format --check`, `uv run pytest`, and live server smoke check.
  - **Dependencies:** Task 9.
  - **Files:** Any files touched during remediation + `docs/spec/001-v1-core-game/tasks.md`, `docs/spec/README.md`.
