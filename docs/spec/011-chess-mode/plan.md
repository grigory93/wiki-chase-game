# Implementation Plan: Team Chess Mode (011)

**Source spec:** [SPEC.md](./SPEC.md)  
**Confirmed intent:** [chess-mode.md](../../intent/chess-mode.md)  
**Refined concept:** [chess-mode.md](../../ideas/chess-mode.md)  
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/21

---

## Overview

Implement **`Team Chess`** (`two_team_chess`), a turn-based, chess-clocked 2-Team mode built directly on Wiki Chase's in-memory FastAPI + vanilla ES module architecture. Teams alternate single moves (forward hop, 1-step `Back`, or multi-hop Trace rollback) on a shared Start → Target race under server-authoritative Fischer clocks (`Blitz 3+3`, `Rapid 5+5` default, `Rapid 10+10`, `Classical 20+20`), permanent opponent-only **Scorched-Earth** link blocking across `Article`, `Page Links`, and `Treemap`, a Host **Board** toggle (`Fog of war` default / `Open board`), full independent navigation while waiting, and a **Final Move** equalizer turn for the 2nd team.

---

## Architecture Decisions

1. **Unified 2-Team Gate (`Room.is_two_team` + `Room.is_chess`):** Replace the 10 `room.mode == GameMode.TWO_TEAM` / `!= GameMode.TWO_TEAM` branches in `room_manager.py` (and `mode === "two_team"` in `app.js`) with `is_two_team`, isolating real-time-only behaviors (drama alerts, `WINNER_DECLARED`/`FINISHED_CONTINUE`) explicitly to `mode == GameMode.TWO_TEAM`. This guarantees Lobby, Team Assignment, Page Pick, Late Joins, Rename/Notes, Suggestions, and Rematch (`play_again`) behave identically with zero code duplication.
2. **Server-Authoritative Clock with Capped Fetch Pause:** Store `chess_remaining_ms` per team plus `chess_turn_started_monotonic` and `chess_clock_paused_at_monotonic` on `Room`. A single per-room asyncio flag timer sleeps for `effective_chess_remaining_ms(room, active_team)` and is cancelled while a move's Wikipedia fetch is in flight (`chess_move_in_flight = True`, wrapped in `asyncio.wait_for(..., timeout=15.0)`). On fetch timeout/error or blocked-redirect bounce, shift `chess_turn_started_monotonic` forward by the exact pause length so zero milliseconds are lost. On valid move commit, deduct elapsed time up to the pause point and add `increment_ms`.
3. **In-Place `link_states_update` Fan-Out:** When a team claims a page (or bounces off an uncached redirect), send `{ type: "link_states_update", node_id, link_states, suggestions }` rather than re-sending `own_article` HTML. This keeps the waiting team's scroll position, Treemap Level 2 zoom, and open `Matches` tab untouched while graying out newly blocked links across all three views instantaneously.
4. **Shared Canonical Redirect Cache (`shared_resolved_redirects`):** Store resolved Wikipedia redirects at the room level (public Wikipedia graph facts) so once either team encounters a redirect alias, `_compute_link_states` marks it `"blocked"` immediately for the rival without revealing any secret title in Fog mode.
5. **DOM-Free Clock Module (`chess_clock.js`):** Place clock formatting (`M:SS`, tenths under 10 s, clamping at `0:00`) and local countdown interpolation in a pure, DOM-free ES module so `node --test tests/js/chess_clock.test.mjs` verifies it directly alongside `treemap_layout.test.mjs`.
6. **Strict Permission Split in `RaceViewController`:** Decouple `isRaceActive` (browsing + Viewer suggestions allowed) from `canDriverAct` (`isDriver && isRaceActive && (!isChess || isOwnTurn)`) so waiting teams get full independent navigation and Viewer link suggestions while Driver move/rollback actions stay cleanly locked.
7. **Strict CSP & WCAG 2.2 AA:** All new HUD clocks, Turn / Final Move banner, and `.is-blocked` cues use CSS classes, SVG attributes, explicit `⊘` symbols, strikethrough, and `aria-disabled` / `aria-current` — zero inline styles or `element.style.*`.

---

## Dependency Order & Task List

### Phase 1: Backend Engine & Contracts
- [x] **Task 1:** Domain models, chess presets, `is_two_team` routing, `play_again` reset & chess awards (`models.py`, `room_manager.py`, `awards.py`, `tests/test_chess_mode.py`)
- [x] **Task 2:** Server chess turn engine, Fischer clocks, capped fetch pause, Scorched-Earth claims, redirect bounce, Final Move equalizer & stalemate/move-limit outcomes (`room_manager.py`, `tests/test_chess_mode.py`)
- [x] **Task 3:** WebSocket projection (`room_state.chess`, Fog vs Open, `"blocked"` link states, `link_states_update`, flag timer, drama-alert suppression) & HTTP/WS wiring (`ws_manager.py`, `main.py`, `tests/test_chess_mode.py`, `tests/test_security.py`)

### Checkpoint 1: Backend & Security Verified
- [x] `uv run pytest` passes (all new chess tests + security tests + existing Team Race & Solo suites)
- [x] `uv run ruff check src tests` and `uv run ruff format --check src tests` pass

### Phase 2: Frontend Clock Helper, Setup & Race UI
- [x] **Task 4:** DOM-free `chess_clock.js` + Node tests, Landing page `Team chess` setup (`index.html`, `landing.js`) & Lobby chess settings badge (`app.js`)
- [x] **Task 5:** Race HUD dual clocks, Turn / Final Move banner, tab-title cue, waiting-turn independent navigation, `link_states_update` in-place patching, `.is-blocked` styling across `Article` / `Page Links` / `Treemap`, Open Board live rival Trace & Reveal Draw/Time UI (`room.html`, `app.js`, `race.js`, `link_nav.js`, `treemap.js`, `trace.js`, `styles.css`)

### Checkpoint 2: Full Verification & 2-Tab Browser Check
- [x] Full pre-push gate green: `uv run ruff check`, `uv run ruff format --check`, `uv run pytest`, `uv run pip-audit --skip-editable`, `node --test tests/js/*.test.mjs`
- [x] Real 2-tab browser playtest against local uvicorn (Fog + Open + Treemap + Final Move Draw + Keyboard + zero console/CSP errors)

### Phase 3: Review, Simplify & Finalize
- [x] **Task 6:** Multi-axis reviews (`code-reviewer`, `security-auditor`, `accessibility-auditor`), remediation, `code-simplification`, re-verification, atomic commits on `feat/chess-mode`, and spec/README status update

---

## Risks and Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Clock drift or false flag during slow Wikipedia fetch | High | Pause clock immediately on move entry, wrap fetch in `asyncio.wait_for(..., 15.0)`, shift `chess_turn_started_monotonic` on retry/bounce, check expiration before pause, cancel timer during flight. |
| Fog-of-war title leak via redirect bounce or `last_move` | High | Dedicated `test_security.py` assertions scanning full serialized WS payloads for rival titles in Fog mode (and draft/notes in Open mode). |
| `mode == TWO_TEAM` miss breaks Lobby/Pick/Rematch for Chess | High | Audit all 10 Python call sites + `app.js` check; add end-to-end integration test running Lobby → Assign → Pick → Countdown → Race → Reveal → Play Again → Lobby. |
| Waiting team loses scroll or Treemap Level 2 zoom when rival moves | Medium | Patch link states & pruned suggestions via lightweight `link_states_update` without re-rendering article HTML or resetting Treemap zoom. |
| Strict CSP violation from dynamic clock/banner updates | High | Zero `element.style.*` or inline `style="..."`; toggle classes and text nodes only; verified by `test_security.py` and live browser console. |
| Blocked links rely on color alone in Treemap `Sections` or `Monochrome` | Medium | Combine muted/hatched fill + dashed stroke + `⊘` symbol + `aria-disabled="true"` + inspector text badge across both palettes. |
