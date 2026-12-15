# Implementation Tasks: Intuitive Race UX, Scout-First Navigation, Rival Telemetry & Wikipedia Previews (V4)

Source plan: [docs/spec/006-intuitive-race-ux/plan.md](./plan.md)

---

## Task 1: Wikipedia article previews, `/api/wiki/preview`, and guest access-gate allowlisting (TDD)

**Description:** Add `ArticlePreview` and `WikiNotFoundError`, implement `MediaWikiClient.fetch_preview` (with URL/title input cleaning, `ns==0` & `missing`/`invalid` checks, HTML-stripped `displaytitle` & 180-char description/extract fallback, strict `https://upload.wikimedia.org` thumbnail validation, and bounded TTL caching) plus `FakeWikiClient.fetch_preview`, expose `GET /api/wiki/preview` (with dedicated `120/min` limiter and `404`/`422`/`502`/`429` semantics) and enriched `GET /api/wiki/random`, and allowlist `/api/wiki/preview` for room guest cookies in `access_gate.py`.

**Acceptance criteria:**
- [ ] `fetch_preview` returns sanitized `ArticlePreview`, coerces non-`upload.wikimedia.org` thumbnail URLs to `None`, raises `WikiNotFoundError` on missing/invalid/non-ns0/`|` titles, and caches hits
- [ ] `GET /api/wiki/preview` returns `200` on valid titles, `404 ARTICLE_NOT_FOUND` on `WikiNotFoundError`, `422 VALIDATION_ERROR` on empty/oversized query, `502 WIKI_UPSTREAM_ERROR` on upstream `WikiClientError`, and `429 RATE_LIMITED` past 120 req/min
- [ ] `access_gate.py` permits `GET /api/wiki/preview` with a valid `wiki_chase_room_access` guest cookie and blocks unauthenticated requests with `401 ACCESS_REQUIRED`

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest tests/test_wiki_client.py tests/test_access_gate.py tests/test_api_and_ws.py -q`
- [ ] Lint clean: `.venv/bin/ruff check src tests`

**Dependencies:** None

**Files likely touched:**
- `src/wiki_chase/models.py`
- `src/wiki_chase/wiki_client.py`
- `src/wiki_chase/access_gate.py`
- `src/wiki_chase/main.py`
- `tests/fakes.py`
- `tests/test_wiki_client.py`
- `tests/test_access_gate.py`

**Estimated scope:** Medium (7 files, small focused additions)

---

## Task 2: Rival pace telemetry, per-anchor section indexing, and per-team `link_states` (TDD)

**Description:** Extend `wiki_sanitizer.py` / `ArticleData` with empty-`<h2>`-safe per-anchor `link_labels`, `link_section_ids`, `section_primary_links`, and `section_prose_links`; add `last_move_at_ms`, `avg_move_ms`, and per-team `resolved_redirects` (including URL-extracted `start_alias_norm` seeding without cross-team leakage) to `TeamState`; and compute sparse `link_states` (`visited` > `dead_end` precedence) in `_own_article_payload`.

**Acceptance criteria:**
- [ ] `ArticleData` maps every prose `link_id` (`L1..Ln`, including 2nd+ duplicates and sections after empty `<h2>` tags) to its cleaned `label`, `section_id`, `nav_link_id`, and `prose_link_ids`
- [ ] `TeamState.last_move_at_ms` and `avg_move_ms` update accurately on `navigate` and `rollback` and project in `room_state`
- [ ] `_own_article_payload` emits redirect-aware `link_states` (`visited` overriding `dead_end`) isolated per team (Team B redirects never affect Team A `link_states`, and URL/alias Start picks are tracked)

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest tests/test_wiki_sanitizer.py tests/test_room_manager.py tests/test_api_and_ws.py -q`
- [ ] Lint clean: `.venv/bin/ruff check src tests`

**Dependencies:** Task 1

**Files likely touched:**
- `src/wiki_chase/models.py`
- `src/wiki_chase/wiki_sanitizer.py`
- `src/wiki_chase/room_manager.py`
- `src/wiki_chase/ws_manager.py`
- `src/wiki_chase/main.py`
- `tests/test_wiki_sanitizer.py`
- `tests/test_room_manager.py`

**Estimated scope:** Medium (7 files)

---

## Task 3: Teammate `suggest_link` validation, FIFO cap, and team-scoped `teammate_link_ping` relay (TDD)

**Description:** Add `LinkSuggestion` and `RoomManager.suggest_link` (resolving exact `section_id` and `nav_link_id` for any prose or sidebar `link_id`, storing up to 8 unique suggestions per node with FIFO eviction, clearing on node transitions, rejecting forged `link_id`s with `INVALID_LINK`, and treating stale-node or phase-transition races as benign `None` no-ops), plus team-only `teammate_link_ping` WebSocket broadcast and `own_article.suggestions` resync support.

**Acceptance criteria:**
- [ ] Teammate Viewer (or Driver) sending `suggest_link` on the active node broadcasts `teammate_link_ping` (with `ping` + authoritative `suggestions` list) strictly to same-team connections only; opposing team receives nothing
- [ ] Clicking a 2nd+ duplicate prose occurrence resolves the exact `section_id` and sidebar `nav_link_id` without falsely matching other sections
- [ ] Suggesting a 9th unique link on the same node evicts the oldest suggestion (FIFO); navigating or rolling back clears `suggestions`
- [ ] Stale `expected_node_id` or post-win phase on `suggest_link` returns cleanly with zero `error` frame or disruptive `own_article` resync; forged `link_id` on current node returns `INVALID_LINK`

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest tests/test_room_manager.py tests/test_api_and_ws.py tests/test_security.py -q`
- [ ] Lint clean: `.venv/bin/ruff check src tests`

**Dependencies:** Task 2

**Files likely touched:**
- `src/wiki_chase/models.py`
- `src/wiki_chase/room_manager.py`
- `src/wiki_chase/ws_manager.py`
- `src/wiki_chase/main.py`
- `tests/test_room_manager.py`
- `tests/test_api_and_ws.py`

**Estimated scope:** Medium (6 files)

---

## Checkpoint 1: After Tasks 1–3 (Backend Foundation)
- [ ] All backend unit, WebSocket privacy, access-gate, and security tests pass
- [ ] `.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests` clean

---

## Task 4: Decluttered Landing/Room shell, `previews.js`, full-width Own Trace floating inspector, and Rival Telemetry HUD

**Description:** Remove instructional clutter from `index.html` and `room.html`; remove `#minimap-opp-box` from `#view-race`; build `previews.js` for `PAGE_PICK` search/random/locked preview cards (with input-edit clearing), `680px` `COUNTDOWN` preview cards, and the dual-trigger HUD `Start` / `◎ Target` hovercard (`#hud-route-preview`); streamline `.race-hud` with focus-preserving `#driver-handoff-menu`, `#btn-follow-driver`, `#rival-telemetry` (unambiguous pace units, sticky `✓ MM:SS`, and `FINISHED_CONTINUE` `"On: <Title>"` disclosure), and cross-browser indeterminate `<progress id="hop-progress">`; and convert `#minimap-own-box` to 100% width with WCAG 1.4.13 overhanging `#inspector-own` (`floatingInspector: true`) while preserving Reveal's permanent `.reveal-trace-inspector`.

**Acceptance criteria:**
- [ ] Landing `01/02/03` strip & `.tip-box` removed; Room helper filler and `#minimap-opp-box` removed from `#view-race`
- [ ] `PAGE_PICK`, `COUNTDOWN`, and HUD `Start`/`◎ Target` dual-trigger popover render Wikipedia thumbnails (or SVG monogram fallback) + 1-line descriptions cleanly
- [ ] `#driver-handoff-menu` preserves keyboard focus across `room_state` updates and closes safely when Driver role ends
- [ ] `#rival-telemetry` renders `Hops`, `Moves · Back`, unambiguous `s/move` pace, live status / sticky `✓ MM:SS`, and revealed active title when spectating `FINISHED_CONTINUE`
- [ ] `#minimap-own-box` spans full width; `#inspector-own` is `hidden` when idle, overhangs below `#minimap-own-box` (`z-index: 37`) without overlapping SVG nodes, supports hover-onto-card + `Escape` dismiss, and `#view-reveal` retains permanent `.reveal-trace-inspector`
- [ ] `#hop-progress` renders visibly across Chrome/Safari/Firefox at `z-index: 35` during hops/rollbacks

**Verification:**
- [ ] JS syntax check: `node --check` across all `src/wiki_chase/static/js/*.js`
- [ ] Zero `.style` mutations in JS, zero `style=` in HTML/SVG, zero `data:` URIs in CSS

**Dependencies:** Checkpoint 1

**Files likely touched:**
- `src/wiki_chase/templates/index.html`
- `src/wiki_chase/templates/room.html`
- `src/wiki_chase/static/js/previews.js`
- `src/wiki_chase/static/js/trace.js`
- `src/wiki_chase/static/js/race.js`
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/css/styles.css`
- `tests/test_api_and_ws.py`
- `tests/test_security.py`

**Estimated scope:** Medium (6 files)

---

## Task 5: Scout-first `Page Links`, visited/dead-end/suggested badges, opt-in `Follow Driver` scroll, and DOM/CSP contract tests

**Description:** Redesign `link_nav.js` and `race.js` for scout-first navigation: compact `220px`-safe single-bar `Page Links` header with inline SVG icons; clicking a link label closes any mobile drawer first and scrolls/highlights in the article while trailing action renders `Hop` (Driver) or `Suggest` (Viewer); render collision-free `visited` (`↺`), `dead_end` (`✕`), and `suggested` (`★ <Nickname>`) badges across `.link-section` headers, `Page Links` rows, and article prose `a.wiki-link` (supporting Viewer prose `click`, `Enter`, and `Space` pings, `#sr-live-announcer` announcements, and toast `Locate` button); make `Follow Driver` scroll opt-in (`false` default, immediately applying cached `_lastDriverScrollRatio` on toggle); and update DOM/ARIA/asset contract tests in `test_api_and_ws.py` and `test_security.py`.

**Acceptance criteria:**
- [ ] Single-bar `#link-nav-panel` header fits without clipping down to `220px` width; sections start collapsed with `★ N`, `↺ N`, and `✕ N` section-header counters when present
- [ ] Clicking `.link-nav-locate-btn` closes mobile drawer (clearing `inert`) and scrolls/highlights in article without hopping; `.link-nav-hop-btn` hops for Driver; `.link-nav-ping-btn` and Viewer prose `a.wiki-link` (`click`/`Enter`/`Space`) send `suggest_link`
- [ ] Prose and `Page Links` compose `visited`, `dead_end`, and `suggested` states cleanly without clobbering or double-speaking Unicode glyphs, and never auto-spoil unvisited Target links
- [ ] Viewer scroll is independent by default; toggling `#btn-follow-driver` ON immediately scrolls to `_lastDriverScrollRatio`
- [ ] Updated DOM ID parity, ARIA contract, versioned asset mount (`previews.js`), and CSP tests pass

**Verification:**
- [ ] Full test suite passes: `.venv/bin/pytest -q`
- [ ] Lint & format pass: `.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests`

**Dependencies:** Task 4

**Files likely touched:**
- `src/wiki_chase/static/js/link_nav.js`
- `src/wiki_chase/static/js/race.js`
- `src/wiki_chase/static/css/styles.css`
- `tests/test_api_and_ws.py`
- `tests/test_security.py`

**Estimated scope:** Medium (5 files)

---

## Checkpoint 2: Full Suite & Real Browser Verification
- [ ] `.venv/bin/pytest -q` and `.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests` pass
- [ ] Multi-tab Chrome verification (`1440×900` and `320×568`) exercises Landing, Page Pick previews, Countdown previews, Full-Width Trace + floating inspector, Rival Telemetry, HUD Target hovercard, Driver handoff menu, Scout-first `Page Links` (`220px` resize + locate vs. `Hop`), visited/dead-end rollback badges, Viewer free scroll + `Follow Driver` + `Suggest` ping (`Enter`/`Space`), `<progress>` hop bar, and Reveal side-by-side traces with `0` console errors

---

## Task 6: Specialist Agent Reviews, Code Simplification & PR Shipping

**Description:** Run fresh-context specialist reviews (`code-reviewer`, `test-engineer`, `accessibility-auditor`, `security-auditor`), remediate all Critical/Required findings, perform a `code-simplification` pass and mutation spot-check, mark `006-intuitive-race-ux` `implemented` in `SPEC.md` and `docs/spec/README.md`, create clean atomic commits on `feat/intuitive-race-ux` (leaving unrelated untracked `docs/CICD_DEPLOYMENT.md`, `docs/CLOUD_DESIGN.md`, and `docs/TOOLS.md` untouched), push to `origin`, and open the GitHub Pull Request.

**Acceptance criteria:**
- [ ] All Critical and Required findings from specialist reviews are resolved and re-verified
- [ ] Code simplification pass leaves full test suite and linters 100% green
- [ ] `SPEC.md` marked `Status: implemented`, `tasks.md` checkboxes completed, `docs/spec/README.md` updated
- [ ] Clean atomic commits pushed to `origin/feat/intuitive-race-ux` and PR opened targeting `main`

**Verification:**
- [ ] `.venv/bin/pytest -q && .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests`
- [ ] `git status -s` shows zero staged/modified tracked files remaining; `gh pr view` confirms live PR URL

**Dependencies:** Checkpoint 2

**Files likely touched:**
- `docs/spec/006-intuitive-race-ux/SPEC.md`
- `docs/spec/006-intuitive-race-ux/tasks.md`
- `docs/spec/README.md`
- Any files refined from review feedback

**Estimated scope:** Small (3–5 files)
