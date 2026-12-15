# Implementation Tasks: Group-Play Polish (V3)

Source plan: [docs/spec/005-group-play-polish/plan.md](./plan.md)

---

## Task 1: Backend balanced late-join logic & `player_joined` WS broadcast (TDD)

**Description:** Allow new players to join active 2-Team rooms (`TEAM_ASSIGNMENT` through `REVEAL`), automatically assigning them to the team with fewer connected players (CSPRNG tie-break), defaulting to Teammate Viewer (or Driver only if that team has no connected Driver), syncing their active article immediately, and broadcasting a `player_joined` notification to existing players. Keep `SOLO` and `ENDED` rooms rejecting newcomers.

**Acceptance criteria:**
- [x] New player joining any 2-Team phase from `TEAM_ASSIGNMENT` through `REVEAL` succeeds and receives a `team_id` on the smaller connected team (random on tie)
- [x] Late joiner becomes Teammate Viewer unless their assigned team has no connected Driver, in which case they become Driver
- [x] Late joiner during `RACING`/`WINNER_DECLARED`/`FINISHED_CONTINUE` receives `room_state` + `own_article` with opponent titles still redacted; existing players receive `player_joined`
- [x] `SOLO`, `ENDED`, duplicate nickname, and full rooms remain rejected

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_room_manager.py tests/test_api_and_ws.py -q`
- [x] Lint clean: `.venv/bin/ruff check src tests`

**Dependencies:** None

**Files likely touched:**
- `src/wiki_chase/room_manager.py`
- `src/wiki_chase/ws_manager.py`
- `src/wiki_chase/main.py`
- `tests/test_room_manager.py`
- `tests/test_api_and_ws.py`

**Estimated scope:** Medium (5 files)

---

## Task 2: Frontend late-join toast & Join Gate copy

**Description:** Handle incoming `player_joined` WebSocket frames in the room frontend by showing a subtle non-blocking toast (`"<Nickname> joined <Team Name>"`) in Race or a brief status notice in pre-race/Reveal stages plus screen-reader live announcement, and update the Join Gate submit label so latecomers joining mid-game see `"Join Game"`.

**Acceptance criteria:**
- [x] Incoming `player_joined` displays a calm non-blocking toast in `#drama-toast-stack` during Race (and auto-dismissing status banner on other screens)
- [x] `#sr-live-announcer` announces late-join arrivals
- [x] Join Gate button reads `"Join Game"` and works seamlessly for both Lobby and mid-game late joins

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_api_and_ws.py tests/test_security.py -q`
- [x] JS syntax & CSP checks pass

**Dependencies:** Task 1

**Files likely touched:**
- `src/wiki_chase/templates/room.html`
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/js/race.js`
- `src/wiki_chase/static/css/styles.css`

**Estimated scope:** Small (4 files)

---

## Checkpoint 1: After Tasks 1–2
- [x] All unit, WS integration, and security tests pass
- [x] `ruff check` and `ruff format --check` pass

---

## Task 3: Backend `TeamState` link/notes validation, Host-only updates & privacy projection (TDD)

**Description:** Add optional `meeting_url` and `notes` to `TeamState`, validate them strictly server-side (`http://`/`https://` URLs <=500 chars with non-empty host & no whitespace; notes <=200 chars), allow Host-only updates during `TEAM_ASSIGNMENT` via `host_rename_teams` and `host_confirm_teams`, and enforce recipient-scoped privacy in `project_room_state` so opposing teams never receive another team's meeting URL or notes.

**Acceptance criteria:**
- [x] `TeamState` stores optional `meeting_url` and `notes`; empty strings normalize to `None`
- [x] `javascript:`, `data:`, schemeless, whitespace-containing, or >500-char URLs are rejected with `INVALID_TEAM_LINK`; >200-char notes rejected with `INVALID_TEAM_NOTES`
- [x] Non-Host players and any phase other than `TEAM_ASSIGNMENT` are rejected
- [x] `project_room_state` exposes `meeting_url` and `notes` ONLY to members of that team (and to Host during `TEAM_ASSIGNMENT`)

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_room_manager.py tests/test_api_and_ws.py tests/test_security.py -q`
- [x] Lint clean: `.venv/bin/ruff check src tests`

**Dependencies:** None

**Files likely touched:**
- `src/wiki_chase/models.py`
- `src/wiki_chase/room_manager.py`
- `src/wiki_chase/ws_manager.py`
- `src/wiki_chase/main.py`
- `tests/test_room_manager.py`
- `tests/test_api_and_ws.py`

**Estimated scope:** Medium (6 files, focused changes)

---

## Task 4: Frontend collapsed Host link/notes disclosure & read-only Page Pick / Race HUD chips

**Description:** Add a collapsed-by-default `<details>` disclosure per team card on `TEAM_ASSIGNMENT` (Host-only) for entering an optional meeting link and short notes, show validation errors cleanly in the Lobby card, and render an unobtrusive read-only team info strip in `PAGE_PICK` and compact HUD link/note controls in `RACING` ONLY when non-empty (zero clutter when blank, zero edit controls in Race).

**Acceptance criteria:**
- [x] Host sees collapsed `<details>` `"Call link & notes (optional)"` on each team card in `TEAM_ASSIGNMENT` with live sync + confirm submission
- [x] Non-Host players see no edit controls; they see a read-only preview on their own team card if set
- [x] In `PAGE_PICK` and `RACING`, team link/notes UI is completely hidden when both fields are empty
- [x] When set, own team members see clickable `https://`/`http://` call link (`rel="noopener noreferrer"`) and read-only note popover in Race HUD without expanding HUD height
- [x] Zero `.style` mutations in JS and zero inline `style=` in HTML

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_api_and_ws.py tests/test_security.py -q`
- [x] DOM ID parity & CSP checks pass

**Dependencies:** Task 3

**Files likely touched:**
- `src/wiki_chase/templates/room.html`
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/css/styles.css`

**Estimated scope:** Small (3 files)

---

## Checkpoint 2: After Tasks 3–4
- [x] All tests pass including privacy & DOM contract tests
- [x] `ruff check` and `ruff format --check` pass

---

## Task 5: Minimal Reveal victory effects (`celebration.js`, trophy pulse, CSS confetti)

**Description:** Create a small CSP-safe ES module `celebration.js` and matching CSS keyframes to display an animated trophy/banner pulse and subtle single-shot 24-piece CSS confetti burst exclusively on `REVEAL` when a winner exists (2-Team win or Solo finish), respecting `prefers-reduced-motion: reduce`, with zero audio and zero mid-race triggers.

**Acceptance criteria:**
- [x] Transitioning into `REVEAL` with `winner_team_id != null` displays the trophy badge, `.is-victory` banner pulse, and single-shot CSS confetti burst
- [x] Time-expired no-winner Reveal, `WINNER_DECLARED`, `FINISHED_CONTINUE`, and subsequent `room_state` updates in `REVEAL` do NOT trigger confetti
- [x] `@media (prefers-reduced-motion: reduce)` hides confetti and disables keyframe motion
- [x] Zero `.style` mutations in JS, zero inline `style=` in HTML, zero external assets/audio

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_api_and_ws.py tests/test_security.py -q`
- [x] JS ES module syntax passes via `node --check`

**Dependencies:** None

**Files likely touched:**
- `src/wiki_chase/static/js/celebration.js`
- `src/wiki_chase/templates/room.html`
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/css/styles.css`
- `tests/test_security.py`

**Estimated scope:** Small (5 files)

---

## Task 6: Upgraded Trace view (instant full-title/timing inspector, scroll fades, Reveal crossings & linked hover)

**Description:** Enhance `trace.js`, `room.html`, `app.js`, and `styles.css` with: (1) an instant hover/focus Node Inspector strip showing full untruncated page titles, hop number, entry time, dwell time, status, and action hints on both live and Reveal traces; (2) horizontal scroll fade hints via CSS classes; (3) crossed-article highlights (`✦`) and crossing summary on 2-Team Reveal; (4) bidirectional linked hover between Reveal SVG nodes and chronological list items (plus dwell time on list items); and (5) clickable/keyboard-activatable Reveal SVG nodes opening canonical Wikipedia URLs. Confirm opponent trace reveals full titles on finish and Reveal. Explicitly exclude any trace pop-up window.

**Acceptance criteria:**
- [x] Hovering or focusing any trace node (live or Reveal) immediately updates its card's inspector with full untruncated article title, hop, timestamp, dwell time, and status (defaulting to active/target node when idle)
- [x] Unrevealed opponent intermediate nodes never expose titles in the inspector (`Hidden article · Hop N`) until own team finishes or room enters `REVEAL`
- [x] Horizontal overflow on `.minimap-svg-host` / `.reveal-svg-host` toggles `.can-scroll-left` / `.can-scroll-right` fade hints
- [x] 2-Team Reveal highlights articles visited by both teams (excluding Start & Target) in both SVG and list + summary pill
- [x] Reveal SVG nodes and list items cross-highlight on hover/focus, and clicking a Reveal node opens its validated Wikipedia URL in a new tab
- [x] Zero `.style` mutations in JS and zero pop-up trace window

**Verification:**
- [x] Tests pass: `.venv/bin/pytest -q`
- [x] Lint & format pass: `.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests`

**Dependencies:** Task 5

**Files likely touched:**
- `src/wiki_chase/static/js/trace.js`
- `src/wiki_chase/templates/room.html`
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/css/styles.css`
- `tests/test_api_and_ws.py`

**Estimated scope:** Medium (5 files)

---

## Checkpoint 3: Real Browser Verification (DevTools)
- [x] Start local server and exercise full 2-Team + 3rd late-join tab flow in Chrome DevTools
- [x] Verify Team Assignment rename + collapsed optional link/notes disclosure, privacy isolation, Page Pick & Race HUD read-only chips
- [x] Verify mid-race late join (balanced team assignment, join toast, immediate article sync)
- [x] Verify Trace hover/focus full-title inspector, scroll fade hints, opponent reveal on finish, Reveal trophy pulse + confetti, crossed-article highlights, and linked SVG↔list hover
- [x] Confirm zero browser console errors, zero CSP violations, and clean accessibility structure

---

## Task 7: Simplification, Five-Axis Code Review & Documentation Wrap-Up

**Description:** Run a focused code-simplification pass over changed files, perform a thorough five-axis review (correctness, readability, architecture, security, performance) plus a mutation test spot-check, mark `005-group-play-polish` implemented in `SPEC.md` and `docs/spec/README.md`, and update `docs/BACKLOG.md` to reflect the shipped items #7–#10.

**Acceptance criteria:**
- [x] Changed code is clean, well-structured, and free of dead code or unnecessary complexity
- [x] All Critical/Required review findings resolved
- [x] Full `pytest` suite and `ruff check` / `ruff format --check` pass cleanly
- [x] `docs/spec/005-group-play-polish/SPEC.md` marked `implemented`, `docs/spec/README.md` updated, and `docs/BACKLOG.md` updated

**Verification:**
- [x] `.venv/bin/pytest -q`
- [x] `.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests`

**Dependencies:** Checkpoint 3

**Files likely touched:**
- `docs/spec/005-group-play-polish/SPEC.md`
- `docs/spec/README.md`
- `docs/BACKLOG.md`
- Any refined source files from review

**Estimated scope:** Small (3–5 files)
