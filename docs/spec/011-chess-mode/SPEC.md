# Spec: Team Chess Mode (Turn-Based, Chess-Clocked Play) — V1

**Iteration:** `011-chess-mode`  
**Status:** implemented  
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/21  
**Base Specs:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md), [005-group-play-polish/SPEC.md](../005-group-play-polish/SPEC.md), [006-intuitive-race-ux/SPEC.md](../006-intuitive-race-ux/SPEC.md), [010-wiki-page-treemap/SPEC.md](../010-wiki-page-treemap/SPEC.md)  
**Confirmed Intent:** [docs/intent/chess-mode.md](../../intent/chess-mode.md)  
**Refined Concept:** [docs/ideas/chess-mode.md](../../ideas/chess-mode.md)

---

## Assumptions

1. **Open Board telemetry:** With `chess_visibility = "open"`, the rival's current article title also appears in the existing `#rival-current-page` slot of the HUD Rival Telemetry bar (in addition to unblurred rival Trace titles and the move title in the Turn Banner).
2. **Late joiners & Driver disconnect:** Existing 2-Team rules apply unchanged — latecomers join the smaller team as Viewer (or Driver if the team has none connected); a disconnected Driver fails over to the next connected teammate while the clock keeps running; a team with zero connected players keeps losing clock time until it reconnects or flags.
3. **First mover:** Chosen uniformly at random with `secrets.choice` at `COUNTDOWN → RACING`, announced at race start.
4. **Fischer increment:** Added to the mover's clock only when a move (forward hop or rollback) is **committed** — never on a rejected move, failed fetch, or bounced blocked redirect.
5. **Concurrency:** While a move's Wikipedia fetch is in flight, the active clock is frozen and further `navigate`, `rollback`, and `handoff_driver` frames are rejected with `MOVE_IN_PROGRESS`.

---

## 1. Objective

Add **`Team Chess`** (`two_team_chess`) as a first-class turn-based 2-Team mode:

- **Who:** Two teams (`Driver` + `Viewers` per side, scaling down to 1v1) who want deliberate, tactical team play instead of speed clicking.
- **What:** Alternating single moves (forward hop, 1-step `Back`, or multi-hop **Trace** rollback — each is 1 move) on a shared Start → Target race, governed by server-authoritative Fischer clocks (`Blitz 3+3`, `Rapid 5+5`, `Rapid 10+10`, `Classical 20+20`), **Scorched-Earth** permanent opponent-only link blocking across `Article`, `Page Links`, and `Treemap`, a Host **Board** setting (`Fog of war` default / `Open board`), full independent navigation while waiting, and a **Final Move** equalizer for the 2nd team.
- **Why:** Give groups room to read, discuss, and contest territory under real chess-clock tension, without changing existing `Team Race` or `Solo` behavior.

---

## 2. Current Behavior (Baseline)

- `GameMode` has only `TWO_TEAM = "two_team"` and `SOLO = "solo"`; `CreateRoomRequest` accepts `{ mode, time_limit_seconds }` (`extra="forbid"`).
- In `RACING`, both teams move simultaneously; `Room` tracks one shared elapsed clock plus an optional global time limit.
- `_compute_link_states` returns only `"visited"` / `"dead_end"`.
- `project_room_state` hides rival intermediate titles until `REVEAL` or until the viewing team has itself finished.
- First team to reach `Target` → `WINNER_DECLARED` (→ optional `FINISHED_CONTINUE`) → `REVEAL`.
- `room_manager.py` gates 2-team behavior with `room.mode == GameMode.TWO_TEAM` at 10 call sites (`create_room`, team assignment, rename/notes, page pick ×2, navigate alerts, rollback alerts, `suggest_link`, `play_again` ×2); `app.js` checks `mode === "two_team"` (late-join toast).
- `compute_awards` builds the Winner award from elapsed seconds and hops.
- `race.js` ties `canViewerSuggest()` to `this.canNavigate`.

---

## 3. Tech Stack

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, `asyncio`. No new Python dependencies.
- **Frontend:** Vanilla ES modules, Jinja2 templates, one stylesheet, strict CSP (`script-src 'self'; style-src 'self'`). No new JS/CSS dependencies.
- **Quality:** `pytest`, `ruff`, `pip-audit`, `node --test`, 2-tab real-browser verification.

---

## 4. Commands

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -v
uv run pip-audit --skip-editable
node --test tests/js/*.test.mjs
uv run uvicorn wiki_chase.main:app --reload --port 8000
```

---

## 5. Project Structure

```text
src/wiki_chase/
├── config.py          # Chess fetch timeout (chess_fetch_timeout_seconds) and per-turn pause-refund cap (chess_max_pause_refund_ms_per_turn)
├── models.py          # GameMode.TWO_TEAM_CHESS, TeamId.other, ChessTimeControl, ChessVisibility, ChessOutcome, CreateRoomRequest fields, TeamState chess fields
├── chess_rules.py     # NEW: pure chess domain logic — clocks, pause/refund cap, Scorched-Earth claims, redirect cache cap, turn commit, stalemate & endgame resolution
├── room_manager.py    # Room.is_two_team / is_chess, move/rollback fetch orchestration, play_again reset (delegating chess rules to chess_rules.py)
├── ws_manager.py      # room_state.chess projection (Fog vs Open), "blocked" link state, link_states_update fan-out, flag timer, chess alert suppression
├── main.py            # POST /api/rooms chess config; WS dispatch errors (NOT_YOUR_TURN, MOVE_IN_PROGRESS, LINK_BLOCKED) & scoped post-pause resync
├── awards.py          # Chess-aware Winner award detail (moves + clock); no Winner award on draws
├── templates/
│   ├── index.html     # "Team chess" mode radio + Time Control & Board controls
│   └── room.html      # Dual chess clocks, Turn / Final Move banner, Reveal draw state
└── static/
    ├── css/styles.css # Clocks, active/low-time states, banner, blocked link styling (Article / Page Links / Treemap)
    └── js/
        ├── chess_clock.js  # NEW: DOM-free clock formatting + local interpolation (importable by node --test)
        ├── chess_hud.js    # NEW: ChessHudController — dual clocks, Turn / Final Move banner, tab title, lobby mode badge
        ├── landing.js      # Mode-dependent fields; submit chess_time_control & chess_visibility
        ├── app.js          # room_state.chess wiring, Open telemetry, Reveal Draw/Time; is-two-team mode checks
        ├── race.js         # isRaceActive vs canDriverAct split, link_states_update handling, blocked-link guards
        ├── link_nav.js     # Blocked row badge + disabled Hop/Suggest
        ├── treemap.js      # Blocked tile styling, aria-disabled, inspector badge, activation guard
        └── trace.js        # Open Board live rival titles; Reveal outcome text
tests/
├── test_chess_mode.py      # NEW: rules, clocks, blocking, Fog vs Open, endgame, rematch
├── test_security.py        # Fog/Open privacy boundaries for Team Chess
├── test_api_and_ws.py      # Team Race & Solo unchanged
└── js/chess_clock.test.mjs # NEW: clock formatting & interpolation
```

---

## 6. Detailed Specification

### 6.1 Room Creation & Models (`models.py`, `index.html`, `landing.js`)

1. **Enums & presets** — names follow chess convention (estimated game length = base + 40 × increment):
   ```python
   class GameMode(StrEnum):
       TWO_TEAM = "two_team"
       TWO_TEAM_CHESS = "two_team_chess"
       SOLO = "solo"

   class ChessTimeControl(StrEnum):
       BLITZ_3_3 = "blitz_3_3"            # 3 min + 3 s
       RAPID_5_5 = "rapid_5_5"            # 5 min + 5 s  (default)
       RAPID_10_10 = "rapid_10_10"        # 10 min + 10 s
       CLASSICAL_20_20 = "classical_20_20"  # 20 min + 20 s

   class ChessVisibility(StrEnum):
       FOG = "fog"    # default
       OPEN = "open"

   ChessOutcome = Literal["win", "win_on_time", "draw"]
   ```
   `CHESS_TIME_CONTROLS: dict[ChessTimeControl, tuple[int, int]]` (initial ms, increment ms): `(180_000, 3_000)`, `(300_000, 5_000)`, `(600_000, 10_000)`, `(1_200_000, 20_000)`. UI labels: `Blitz — 3+3`, `Rapid — 5+5`, `Rapid — 10+10`, `Classical — 20+20`.

2. **`POST /api/rooms` (additive, approved):**
   ```python
   class CreateRoomRequest(BaseModel):
       model_config = ConfigDict(extra="forbid")
       mode: GameMode = GameMode.TWO_TEAM
       time_limit_seconds: int | None = Field(default=None, ge=60, le=7200)
       chess_time_control: ChessTimeControl | None = None
       chess_visibility: ChessVisibility | None = None
   ```
   - `two_team_chess`: `chess_time_control` defaults to `RAPID_5_5`, `chess_visibility` to `FOG`; `time_limit_seconds` forced to `None`.
   - Other modes: chess fields forced to `None` (existing clients unaffected).

3. **Landing UI:** 3rd `Mode` radio — **Team chess** / *"Take turns on a chess clock and block links"*. When selected, hide `Time Limit` and show `#chess-options`: **Time Control** select (`Rapid — 5+5` preselected) and **Board** radios (`Fog of war` — *"Other team's pages stay hidden"*, checked; `Open board` — *"See the other team's moves"*). Other modes show `Time Limit` and hide `#chess-options`.

4. **Shared 2-team flows — `is_two_team` rule:** Add `Room.is_two_team` (`mode in {TWO_TEAM, TWO_TEAM_CHESS}`) and `Room.is_chess`. **Every** existing `room.mode == GameMode.TWO_TEAM` / `!= GameMode.TWO_TEAM` check in `room_manager.py` (all 10 sites in §2) switches to `is_two_team`, unless the branch is real-time-specific (navigate/rollback drama alerts, `WINNER_DECLARED` / `FINISHED_CONTINUE`), which gate on `mode == TWO_TEAM` explicitly. Same for `app.js` (`mode === "two_team"` → helper `isTwoTeamMode(state)`). Lobby shows a settings badge, e.g. `Team chess · Rapid 5+5 · Fog of war`.

### 6.2 Turn Engine & Fischer Clocks (`room_manager.py`, `ws_manager.py`)

1. **State.**
   - `Room`: `chess_time_control`, `chess_visibility`, `chess_first_mover`, `chess_active_turn`, `chess_turn_number` (full-move number as in chess notation: starts at 1, +1 each time the turn returns to the first mover), `chess_turn_started_monotonic`, `chess_clock_paused_at_monotonic` (non-null only during a move fetch), `chess_turn_pause_refunded_ms` (cumulative pause time refunded on the current turn), `chess_move_in_flight`, `chess_final_move_team_id`, `chess_last_move` (`{team_id, kind: "move"|"rollback", steps, move_number, canonical_title, display_title}`), `chess_outcome`, `shared_resolved_redirects: dict[str, str]` (room-wide redirect cache; public Wikipedia data, bounded to `2,000` entries).
   - `TeamState`: `chess_remaining_ms: int | None`, `claimed_canonical_titles: set[str]` (never contains Start/Target).

2. **Race start.** Both clocks = initial ms; reset claims, redirect cache, last move, final-move team, outcome; pick first mover; `turn_number = 1`; start turn; schedule flag timer.

3. **Effective remaining time** (`effective_chess_remaining_ms`): inactive team → stored value; active team in `RACING` → stored value − time since turn start, measured to the pause point if paused, floored at 0 (see §7).

4. **Move / rollback lifecycle.**
   1. Require `RACING`, sender is Driver, `team == chess_active_turn` (`NOT_YOUR_TURN`), not in flight (`MOVE_IN_PROGRESS`).
   2. If effective remaining ≤ 0 → flag loss (§6.3) and stop.
   3. Validate node/link/ancestor. **Fast blocked check** (navigate): if the link's normalized target, or its cached redirect, is in the rival's claims → `LINK_BLOCKED`, no turn/clock change.
   4. Freeze clock (`move_in_flight = True`, `paused_at = now`), suspend flag timer.
   5. Fetch with a **15 s cap** (`Settings.chess_fetch_timeout_seconds`, via `asyncio.wait_for`). Timeout or `WikiClientError` → shift turn start forward by the pause length up to the **30 s per-turn pause-refund cap** (`Settings.chess_max_pause_refund_ms_per_turn`, preventing repeated failed/bounced fetches from stalling a clock indefinitely), clear flight/pause, reschedule timer, raise `WIKI_FETCH_FAILED`; turn kept.
   6. Re-validate phase and turn after the await.
   7. **Redirect bounce** (navigate): cache `raw_norm → next_norm` in `shared_resolved_redirects` (up to `2,000` entries). If `next_norm` (not Start/Target) is rival-claimed → resume clock (subject to the 30 s per-turn refund cap), push `link_states_update` to the active team, run the stalemate check (§6.3), then raise `LINK_BLOCKED`:
      - Fog: `"That link leads to an unavailable page. Pick another move."` (no title)
      - Open: `"That link leads to {display_title}, claimed by {rival}."`
   8. **Commit:** deduct turn time up to the pause point, add increment; apply the existing node/trace mutation (rollback of any depth = `total_moves += 1`, `rollback_count += 1`); on forward hop add `next_norm` to own claims unless Start/Target (claims are never removed); prune rival suggestions now targeting a claimed page; set `chess_last_move`; clear flight/pause; evaluate endgame / handoff (§6.3).

5. **Flag timer.** One per-room task sleeps for the active team's effective remaining time whenever `RACING`. If it wakes while `chess_move_in_flight` is true, it polls briefly (`0.25 s`) instead of exiting so an unexpected fetch failure cannot silently strand a clock at `0:00`; once clear, if remaining ≤ 0 → flag loss and broadcast `room_state`.

### 6.3 Blocking, Endgame & Draw Rules

1. **Scorched-Earth blocking (opponent-only, permanent).** A team's claims block the rival everywhere; never the team itself. Start and Target (incl. `target_aliases`) are immune. `_compute_link_states` in chess returns `"blocked"` first (resolving via `shared_resolved_redirects` and team redirects), else `"visited"` / `"dead_end"`. Under sequential turns, `"blocked"` never overlaps own `"visited"` / `"dead_end"`.

2. **Outcomes** (`first` = first mover, `second` = the other). All go directly `RACING → REVEAL` (no `WINNER_DECLARED` / `FINISHED_CONTINUE`) and clear `node_articles`.

   | Situation | Result |
   | :-- | :-- |
   | `first` reaches Target on move N | Match continues: `chess_final_move_team_id = second`, turn → `second` (Final Move) |
   | Final Move: `second` reaches Target | `draw` — "Both teams reached {Target} in N moves." |
   | Final Move: `second` makes any other move | `win` for `first` |
   | Final Move: `second` flags | `win_on_time` for `first` |
   | Final Move: `second` has no legal moves | `win` for `first` (it already finished) |
   | `second` reaches Target with no Final Move pending | `win` for `second` (first already played move N) |
   | Active team flags (`0:00`) | `win_on_time` for the rival |
   | Incoming team is on Start and every outgoing link is rival-claimed (known redirects included) | `draw` — stalemate |
   | Incoming team has reached `max_moves_per_team` (500) | `draw` — move limit |

   `end_reason` carries the one-line explanation; `chess_outcome` is `win` / `win_on_time` / `draw`.

3. **Handoff.** If no outcome: switch turn, bump `turn_number` when the turn returns to `first`, run stalemate and move-limit checks for the incoming team, start its turn, schedule flag timer.

4. **Visibility during Final Move.** The existing "finished team sees rival titles" rule applies: in Fog, `first` sees `second`'s path while waiting on the Final Move (harmless; `first` cannot act). `second` does not see `first`'s path until `REVEAL`.

### 6.4 WebSocket Contract (additive, approved)

1. **`room_state.chess`** (`null` for non-chess modes):
   ```json
   "chess": {
     "time_control": "rapid_5_5",
     "initial_ms": 300000,
     "increment_ms": 5000,
     "visibility": "fog",
     "first_mover_team_id": "A",
     "active_turn_team_id": "B",
     "turn_number": 3,
     "final_move_team_id": null,
     "outcome": null,
     "move_in_flight": false,
     "clocks_ms": { "A": 287400, "B": 294100 },
     "last_move": { "team_id": "A", "kind": "move", "steps": 0, "move_number": 3, "display_title": null }
   }
   ```
   Plus `teams[id].claimed_count` (count only).
   - **Fog vs Open:** `include_titles = is_own or is_reveal or viewer_finished or (is_chess and visibility == OPEN and phase == RACING)`. `last_move.display_title` only for own team, Open board, or Reveal.
   - In Open board this also exposes `picked_display_title` (which team picked Start vs Target). Accepted: both titles are public once racing.
   - `draft_pick_title`, `meeting_url`, `notes` stay team-private in **both** visibilities.

2. **New `link_states_update` (server → client):** `{ type, node_id, link_states, suggestions }`, sent to a team when its link states or suggestions change without changing article (rival claim, redirect bounce). Clients ignore stale `node_id`; otherwise patch Article / Page Links / Treemap in place (no scroll, zoom, or `Matches` reset).

3. **No drama alerts in Chess mode.** `move`, `rollback`, `paths_crossed` (impossible anyway), and `match_point` are all suppressed; the Turn Banner and `aria-live` announcement are the only move notifications.

4. **`suggest_link`:** allowed for Viewers throughout `RACING` (own turn or waiting); rejected with `LINK_BLOCKED` on a blocked link.

### 6.5 Frontend

1. **Dual chess clocks (HUD).** In chess, hide `#race-clock` / `#hud-time-cap`; show `#chess-clocks` (`role="region"`, `aria-label="Chess clocks"`): own clock first, rival second, `M:SS` (tenths under 10 s). Active clock: `.is-active-turn` + indicator glyph + `aria-current="true"`. Low time (≤ 15 s): `.is-low-time` (no motion under `prefers-reduced-motion`). Only the active clock ticks locally (via `chess_clock.js`), frozen while `move_in_flight`, re-anchored on every `room_state`.

2. **Turn Banner** (slim slot under the HUD):
   - Driver, own turn: `Your turn — Move 3 · Pick a link or go back`
   - Viewer, own turn: `Your team's turn — Move 3 · Suggest a link`
   - Waiting: `Waiting for Team B — Move 3 · Browse and plan` (+ `Suggest links while waiting` for Viewers)
   - Last move context: Fog `Team B moved` / `Team B went back 2 steps`; Open `Team B → France`.
   - Final Move: `second` sees `Final move — reach {Target} now to draw`; `first` sees `You reached {Target} — waiting for Team B's final move`.
   - Turn changes announced via `#sr-live-announcer`. Tab title in `RACING`: `● Your turn — Wiki Chase` / `Waiting — Wiki Chase`; restored to `Wiki Chase` afterwards.

3. **Independent navigation while waiting.** `RaceViewController` splits `isRaceActive`, `canDriverAct` (`isDriver && isRaceActive && (!isChess || isOwnTurn)`), and `canViewerSuggest()` (`!isDriver && isRaceActive && !isSolo && currentNodeId`). While waiting, everyone can switch `Article | Treemap`, zoom/inspect Treemap, browse `Page Links`, use `Matches`, scroll / Follow Driver, inspect Trace; Viewers can suggest. The Driver's `Back`, Trace rollback, and hop actions are disabled with a `Wait for your turn` cue.

4. **`blocked` links (WCAG 2.2 AA, never color alone):**
   - **Article:** `.is-blocked`, `aria-disabled="true"`, strikethrough + muted ink + `⊘`, `title="Claimed by the other team"`; activation is a no-op.
   - **Page Links:** `.is-blocked` row, `Claimed ⊘` badge, Hop/Suggest disabled; label click still locates.
   - **Treemap:** `.is-blocked` tile (hatched/muted + dashed border + `⊘`, AA in both palettes), `aria-disabled`, not activatable in Level 2, inspector shows `Claimed by the other team`.

5. **Reveal & awards.**
   - Headline: `win` → `{Winner} wins in {N} moves`; `win_on_time` → `{Winner} wins on time`; `draw` → **`Draw`** with `end_reason` as the one-line detail (neutral styling, no confetti).
   - `compute_awards(teams, winner_team_id, mode)`: chess Winner detail = `"{Team} reached the target in {N} moves ({M:SS} left)."` or `"{Team} won on time."`; no Winner award on a draw (no dedicated draw award). Biggest Rabbit Hole and Most Detours unchanged. `Award` model unchanged.
   - Team cards show final remaining clocks.

### 6.6 Rematch (`play_again`)

Chess rematch follows the `Team Race` path via `is_two_team`: return to `LOBBY`, clear team assignments and Drivers, and reset all chess state (clocks, claims, redirect cache, turn, final move, last move, outcome, flight/pause). `chess_time_control` and `chess_visibility` are preserved. First mover is re-drawn at the next race start.

---

## 7. Code Style

Follow existing conventions (strict typing, Pydantic `extra="forbid"`, Ruff `E,F,I,B,UP,S`, `secrets` for randomness, no inline styles or `element.style.*`).

```python
def effective_chess_remaining_ms(room: Room, team_id: TeamId) -> int:
    """Return authoritative remaining chess clock milliseconds for team_id."""
    team = room.teams[team_id]
    base_ms = team.chess_remaining_ms or 0
    if (
        not room.is_chess
        or room.phase != RoomPhase.RACING
        or room.chess_active_turn != team_id
        or room.chess_turn_started_monotonic is None
    ):
        return base_ms
    ref = room.chess_clock_paused_at_monotonic or time.monotonic()
    spent_ms = max(0, int((ref - room.chess_turn_started_monotonic) * 1000))
    return max(0, base_ms - spent_ms)
```

---

## 8. Testing Strategy

1. **`tests/test_chess_mode.py`** (offline via `FakeWikiClient`):
   - Room creation: all four presets, `fog` / `open`, defaults (`rapid_5_5`, `fog`), chess fields ignored for other modes.
   - Turns: random first mover, `NOT_YOUR_TURN`, `MOVE_IN_PROGRESS`.
   - Rollback: 1-step and multi-hop each = 1 move + increment; claims survive rollback.
   - Blocking: opponent-only, Start/Target immune, `link_states_update` to the waiting team, rival suggestions pruned, `suggest_link` on blocked link rejected.
   - Redirect bounce: no turn/clock cost, redirect cached, Fog message without title, Open message with title.
   - Clocks: slow fetch costs no time; fetch > 15 s fails with turn kept and zero time lost; exact increment; flag on move entry and on timer → `win_on_time`.
   - Endgame: every row of the §6.3 outcome table (Final Move draw / win / flag / no-legal-moves; second-first win; stalemate draw; move-limit draw).
   - Rematch: returns to `LOBBY`, state reset, settings preserved.
   - `is_two_team`: team assignment, page pick, late joins, rename/notes, suggestions all work in chess.
2. **Security/regression:** Fog chess leaks no rival intermediate titles, draft picks, team notes/links, or bounced-redirect titles before `REVEAL`; Open chess exposes racing titles but still hides drafts and notes/links; CSP tests pass; `Team Race` and `Solo` suites unchanged.
3. **`tests/js/chess_clock.test.mjs`:** formatting (`M:SS`, tenths under 10 s, clamp at `0:00`), interpolation, freeze while in flight.
4. **Browser (2+ tabs, local uvicorn):** full Fog and Open matches — zero console/CSP errors, turn handoff + tab title, ticking + increment, blocked links in all three views, waiting-turn browsing + Viewer suggestions, multi-hop rollback, Final Move draw, keyboard navigation.

---

## 9. Boundaries

- **Always:** server-authoritative rules/turns/clocks/blocking; strict CSP; `sessionStorage` only; non-color cues for blocked links and active turn; full pre-push gate + 2-tab browser check.
- **Ask first:** new dependencies; contract changes beyond §6.1 / §6.4; changes to `Team Race` or `Solo` rules.
- **Never:** leak rival titles/drafts/notes in Fog (or drafts/notes in Open); let Wikipedia latency burn a clock; block Start or Target; weaken security tests; commit secrets.

---

## 10. Success Criteria

- [x] Host creates a `Team chess` room with `Blitz 3+3`, `Rapid 5+5` (default), `Rapid 10+10`, or `Classical 20+20`, and `Fog of war` (default) or `Open board`.
- [x] Teams alternate single moves (hop, `Back`, or multi-hop Trace rollback); out-of-turn actions are blocked in UI and on the server.
- [x] Clocks tick only on the active turn, pause during fetches (capped at 15 s with no time lost), add the increment on committed moves, and end the match at `0:00`.
- [x] Every intermediate page a team enters is permanently blocked for the rival across `Article`, `Page Links`, and `Treemap` (live `link_states_update`, non-color AA cues); Start, Target, and own pages are never blocked; blocked redirects bounce at no cost and leak no title in Fog.
- [x] Both teams can browse freely while waiting; Viewers can suggest unblocked links anytime.
- [x] Turn changes show the Turn Banner, an `aria-live` announcement, and the tab-title cue; no drama alerts fire in Chess mode.
- [x] All §6.3 outcomes resolve correctly and go straight to `REVEAL`; draws display simply as `Draw`.
- [x] Rematch returns to the Lobby with settings preserved.
- [x] `pytest`, `ruff`, `pip-audit`, `node --test`, and 2-tab browser checks pass with no `Team Race` / `Solo` regressions.

---

## 11. Known Risks

- **Long matches vs. Host disconnect:** A `Classical 20+20` match can exceed 40 minutes; a Host disconnect still ends the room for everyone (see `docs/BACKLOG.md` #1). Not addressed in V1.
- **Room idle eviction:** `room_idle_ttl_seconds = 7200` is reset by every move, so normal play is safe.

---

## 12. Out of Scope (Deferred)

- Move History sidebar — protects race space.
- Fog "Footprint Echo" alerts — keeps Fog and Open distinct.
- Draw offers, resign, premoves, audio chimes, ratings, AI opponents, Solo chess.
- First-mover swap on rematch / match series score.
- Target-link auto-highlight / final-hop assist — `docs/BACKLOG.md` #12.
- Host reconnect grace period — `docs/BACKLOG.md` #1.

---

## 13. Resolved Decisions (review of 2026-12-26)

Preset names follow chess convention · default `Rapid 5+5` · Final Move with no legal moves → first mover wins · all drama alerts (incl. `match_point`) suppressed in Chess · one full-move counter · all 2-team checks via `is_two_team` · 15 s fetch-pause cap (`Settings.chess_fetch_timeout_seconds`) · 30 s per-turn pause-refund cap (`Settings.chess_max_pause_refund_ms_per_turn`) · `handoff_driver` rejected with `MOVE_IN_PROGRESS` during an in-flight chess fetch · `shared_resolved_redirects` bounded to 2,000 entries · flag timer polls during in-flight fetches instead of exiting · move limit → Draw · draws shown simply as `Draw`, no draw award · DOM-free `chess_clock.js` + `chess_hud.js` HUD controller + `chess_rules.py` domain module · Final Move visibility and Open-board pick authorship accepted · Host-disconnect risk noted · HTTP and WebSocket changes approved.
