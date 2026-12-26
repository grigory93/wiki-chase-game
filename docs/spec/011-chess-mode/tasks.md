# Tasks: Team Chess Mode (011)

**Plan:** [plan.md](./plan.md) · **Spec:** [SPEC.md](./SPEC.md)

---

## Task 1: Backend Models, Chess Presets, `is_two_team` Routing & Awards

**Description:** Add `GameMode.TWO_TEAM_CHESS`, `ChessTimeControl`, `ChessVisibility`, `ChessOutcome`, `CHESS_TIME_CONTROLS`, and additive `CreateRoomRequest` validation in `models.py`; add `Room.is_two_team` / `Room.is_chess` and route all shared 2-team paths (including `play_again` reset) in `room_manager.py`; and update `awards.py` for chess wins (moves + clock / on time) and draws (no Winner award).

**Acceptance criteria:**
- [x] `CreateRoomRequest` defaults `chess_time_control` to `rapid_5_5` and `chess_visibility` to `fog` for `two_team_chess` (forcing `time_limit_seconds=None`) and ignores chess fields for `two_team` / `solo`.
- [x] All shared 2-team flows (create, assign, rename/notes, draft/lock pick, late join, suggest, `play_again` rematch) work cleanly for `two_team_chess` via `is_two_team`.
- [x] `compute_awards` produces chess-specific Winner details for `win` / `win_on_time` and omits the Winner award on `draw`.

**Verification:**
- [x] Tests pass: `uv run pytest tests/test_chess_mode.py tests/test_api_and_ws.py`
- [x] Lint passes: `uv run ruff check src tests`

**Dependencies:** None  
**Files likely touched:** `src/wiki_chase/models.py`, `src/wiki_chase/room_manager.py`, `src/wiki_chase/awards.py`, `tests/test_chess_mode.py`  
**Estimated scope:** Medium (4 files)

---

## Task 2: Backend Chess Turn, Fischer Clock, Blocking & Endgame Engine

**Description:** Implement the authoritative server-side chess engine in `room_manager.py`: CSPRNG first mover, alternating turns (`NOT_YOUR_TURN`), concurrency guard (`MOVE_IN_PROGRESS`), `effective_chess_remaining_ms`, 15 s capped fetch pause (zero time lost on failure/bounce), Fischer increments, permanent opponent-only Scorched-Earth claims (Start/Target immune), `shared_resolved_redirects` caching & Fog-safe redirect bounce, multi-hop rollback as 1 move, rival suggestion pruning, Final Move equalizer, stalemate & 500-move-limit draws, and `check_chess_clock`.

**Acceptance criteria:**
- [x] Out-of-turn moves fail with `NOT_YOUR_TURN`; concurrent in-flight moves fail with `MOVE_IN_PROGRESS`.
- [x] Slow fetches do not deduct clock time; fetches exceeding 15 s fail with `WIKI_FETCH_FAILED`, keeping turn and clock intact.
- [x] Valid hops and rollbacks (1-step or multi-hop) advance the turn, add the exact Fischer increment, and preserve permanent claims on rollback.
- [x] Uncached blocked redirects bounce with zero turn/clock penalty, cache the redirect, and omit the title in `fog` while naming it in `open`.
- [x] All 9 outcome table branches in SPEC §6.3 resolve accurately straight to `REVEAL`.

**Verification:**
- [x] Tests pass: `uv run pytest tests/test_chess_mode.py`
- [x] Lint passes: `uv run ruff check src tests`

**Dependencies:** Task 1  
**Files likely touched:** `src/wiki_chase/room_manager.py`, `tests/test_chess_mode.py`  
**Estimated scope:** Small (2 files)

---

## Task 3: WebSocket Projection, `link_states_update`, Flag Timer & HTTP Wiring

**Description:** Extend `ws_manager.py` and `main.py` to accept chess room options on `POST /api/rooms`, emit `room_state.chess` and `teams[id].claimed_count` with strict Fog vs Open projection, classify `"blocked"` links in `_compute_link_states`, push `link_states_update` on rival claims and redirect bounces, schedule/cancel the per-room flag timer cleanly, and suppress all drama alerts in Chess mode.

**Acceptance criteria:**
- [x] `POST /api/rooms` creates `two_team_chess` rooms with chosen or default preset & visibility.
- [x] `room_state.chess` is `null` for non-chess modes and complete for `two_team_chess`; Fog mode leaks zero rival titles, draft picks, team notes, or bounced-redirect titles; Open mode exposes racing titles while still hiding draft picks and team notes/links.
- [x] Waiting team receives `link_states_update` immediately when rival claims a page, with newly blocked suggestions pruned.
- [x] Flag timer triggers `win_on_time` → `REVEAL` automatically on expiration and pauses cleanly during fetches.
- [x] Zero `drama_alert` frames are emitted in `two_team_chess`.

**Verification:**
- [x] Tests pass: `uv run pytest tests/test_chess_mode.py tests/test_security.py tests/test_api_and_ws.py`
- [x] Lint & format pass: `uv run ruff check src tests && uv run ruff format --check src tests`

**Dependencies:** Task 2  
**Files likely touched:** `src/wiki_chase/ws_manager.py`, `src/wiki_chase/main.py`, `tests/test_chess_mode.py`, `tests/test_security.py`  
**Estimated scope:** Medium (4 files)

---

## Checkpoint 1: Backend & Security Verified
- [x] `uv run pytest -v` passes with zero regressions
- [x] `uv run ruff check src tests && uv run ruff format --check src tests` passes

---

## Task 4: DOM-Free `chess_clock.js`, Landing Page Setup & Lobby Badge

**Description:** Create pure DOM-free `static/js/chess_clock.js` with Node unit tests (`tests/js/chess_clock.test.mjs`), add the `Team chess` 3rd mode + conditional Time Control (`Blitz 3+3`, `Rapid 5+5` default, `Rapid 10+10`, `Classical 20+20`) and Board (`Fog of war` / `Open board`) controls to `index.html` and `landing.js`, and display the chess settings badge in Lobby (`app.js`).

**Acceptance criteria:**
- [x] `chess_clock.js` formats `M:SS`, shows tenths under 10 s (`0:09.4`), clamps at `0:00`, interpolates active clocks, and freezes when `move_in_flight` is true.
- [x] Selecting `Team chess` on Landing swaps `Time Limit` for Time Control (`Rapid — 5+5` selected) and Board (`Fog of war` checked) and submits them to `POST /api/rooms`.
- [x] Lobby displays the chess time control and board visibility cleanly.

**Verification:**
- [x] JS tests pass: `node --test tests/js/*.test.mjs`
- [x] Syntax check: `node --check src/wiki_chase/static/js/chess_clock.js && node --check src/wiki_chase/static/js/landing.js`

**Dependencies:** Task 3  
**Files likely touched:** `src/wiki_chase/static/js/chess_clock.js`, `tests/js/chess_clock.test.mjs`, `src/wiki_chase/templates/index.html`, `src/wiki_chase/static/js/landing.js`, `src/wiki_chase/static/css/styles.css`  
**Estimated scope:** Medium (5 files)

---

## Task 5: Frontend Chess Race HUD, Turn Banner, Waiting Navigation & Blocked States

**Description:** Build the complete chess racing & reveal UI across `room.html`, `app.js`, `race.js`, `link_nav.js`, `treemap.js`, `trace.js`, and `styles.css`: dual HUD clocks with active/low-time states, Turn & Final Move banner with `aria-live` announcements and tab-title cue, `isRaceActive` vs `canDriverAct` waiting-turn split (full browsing + Viewer suggestions while waiting), in-place `link_states_update` patching, WCAG AA non-color `.is-blocked` cues across `Article`, `Page Links`, and `Treemap`, Open Board `#rival-current-page` and live rival Trace titles, and Reveal Draw / Win-on-Time + remaining clock display.

**Acceptance criteria:**
- [x] Zero inline `style="..."` or `element.style.*` mutations (strict CSP compliant).
- [x] Dual clocks tick only for the active side, show tenths under 10 s, pause during `move_in_flight`, and mark active turn & low time without relying on color alone.
- [x] Waiting teams browse `Article`, `Treemap`, `Page Links`, `Matches`, and Trace freely and Viewers can suggest links; Driver move/rollback controls are clearly gated when waiting.
- [x] `link_states_update` grays out newly blocked links in-place across all 3 views without resetting scroll position, Treemap zoom, or `Matches`.
- [x] Blocked links show `⊘` + strikethrough/muted + `aria-disabled="true"` across `Article`, `Page Links`, and `Treemap` (both `Sections` and `Monochrome` palettes).
- [x] Reveal displays `Draw` cleanly (no confetti) and shows remaining clocks on team cards.

**Verification:**
- [x] Full gate passes: `uv run ruff check src tests && uv run ruff format --check src tests && uv run pytest -v && uv run pip-audit --skip-editable && node --test tests/js/*.test.mjs`

**Dependencies:** Task 4  
**Files likely touched:** `src/wiki_chase/templates/room.html`, `src/wiki_chase/static/js/app.js`, `src/wiki_chase/static/js/race.js`, `src/wiki_chase/static/js/link_nav.js`, `src/wiki_chase/static/js/treemap.js`, `src/wiki_chase/static/js/trace.js`, `src/wiki_chase/static/css/styles.css`  
**Estimated scope:** Large (7 files — split implementation cleanly into 5a: HUD/app/trace/Reveal and 5b: race/link_nav/treemap/CSS blocked states)

---

## Checkpoint 2: Live 2-Tab Browser Verification
- [x] Start local uvicorn and play through full `Team chess` matches across 2+ tabs:
  - Create room with `Team chess` (`Rapid 5+5`, `Fog of war` & `Open board`)
  - Dual clocks ticking, increment on move, Turn Banner & `● Your turn` tab title
  - Scorched-Earth blocking live across `Article`, `Page Links`, and `Treemap` (`Sections` & `Monochrome`)
  - Waiting-turn independent browsing + Viewer link suggestion
  - Multi-hop Trace rollback as 1 move (claimed page stays blocked)
  - Final Move equalizer → `Draw` in Reveal + `Play Again` back to Lobby
  - Zero console / CSP errors & keyboard navigation verified

---

## Task 6: Multi-Axis Reviews, Simplification, Final Verification & Docs

**Description:** Run `code-reviewer`, `security-auditor`, and `accessibility-auditor` on the full `feat/chess-mode` diff; fix every valid finding; run a `code-simplification` pass; re-run full verification gate and browser check; mark `SPEC.md` `implemented`, check off `tasks.md`, update `docs/spec/README.md`, and ensure clean atomic commits on `feat/chess-mode`.

**Acceptance criteria:**
- [x] All code, security, and accessibility audit findings addressed.
- [x] Full pre-push gate + `node --test` + 2-tab browser check green after final edits.
- [x] `SPEC.md`, `tasks.md`, and `docs/spec/README.md` reflect implemented & verified status; working tree clean on `feat/chess-mode`.

**Verification:**
- [x] `uv run ruff check src tests && uv run ruff format --check src tests && uv run pytest -v && uv run pip-audit --skip-editable && node --test tests/js/*.test.mjs && git status --short`

**Dependencies:** Checkpoint 2  
**Files likely touched:** `docs/spec/011-chess-mode/SPEC.md`, `docs/spec/011-chess-mode/tasks.md`, `docs/spec/README.md`, plus any review-remediated files  
**Estimated scope:** Small–Medium
