# Spec Delta: Group-Play Polish — Late Joins, Team Links/Notes, Reveal Effects & Trace UX (V3)

**Iteration:** `005-group-play-polish`  
**Status:** implemented  
**Base Specs:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md), [002-v2-focused-ui-ux/SPEC.md](../002-v2-focused-ui-ux/SPEC.md)  
**Confirmed Intent:** [docs/intent/v3-group-play-polish.md](../../intent/v3-group-play-polish.md)

---

## 1. Objective

Deliver four targeted, low-clutter group-play upgrades promoted from [docs/BACKLOG.md](../../BACKLOG.md) items #7, #8, #9, and #10:

1. **Balanced Late Joins (2-Team Mode):** Allow latecomers to join any active 2-Team room phase (`TEAM_ASSIGNMENT` through `REVEAL`) without blocking them at the door, automatically balancing teams by connected player count (with a fair CSPRNG tie-break) and syncing them straight into live gameplay.
2. **Optional Per-Team Meeting Link & Notes (Host-Only in Team Assignment):** Extend the existing Host team-renaming flow (`Team A` / `Team B`) on the `TEAM_ASSIGNMENT` screen with a collapsed-by-default optional meeting URL (`http://`/`https://`) and short note per team—staying completely invisible when left blank and rendering read-only for that team's members only during setup and racing (zero edit controls in the Race UI).
3. **Minimal Reveal-Screen Victory Effects:** Celebrate match wins cleanly on the `REVEAL` screen only via an animated trophy + winner banner pulse and a subtle, single-shot, CSP-safe CSS confetti burst (zero audio, zero mid-race clutter, full `prefers-reduced-motion` support).
4. **Upgraded Trace View (No Pop-up Window):** Preserve the compact, zero-overlap SVG trace while adding an instant styled hover/focus node inspector (full untruncated page name, hop number, timestamp, dwell time, and status), horizontal scroll fade hints, crossed-article highlights on Reveal, linked hover between Reveal SVG nodes and the timestamped list, and clickable Wikipedia links on Reveal nodes—while confirming opponent trace titles reveal cleanly to finishing teams and on Reveal.

---

## 2. Current Behavior (V2 Baseline)

- **Late Joins (`room_manager.py` §3.3):** Any new `client_token` attempting to join once `room.phase != RoomPhase.LOBBY` is rejected with `MATCH_STARTED` (`"This match has already started; late joins are not allowed."`).
- **Team Customization (`room_manager.py`, `room.html`, `app.js`):** Host can rename Team A / Team B (max 24 chars, defaults `Team A` / `Team B`) during `TEAM_ASSIGNMENT` via `host_rename_teams` / `host_confirm_teams`. There are no optional per-team meeting URL or team notes fields.
- **Game Over / Reveal (`room.html`, `trace.js`, `app.js`):** Reaching `REVEAL` renders a static header, award cards, and trace cards with no victory animation or celebratory visual cue.
- **Trace View (`trace.js`, `app.js`, `ws_manager.py`):**
  - SVG labels truncate to 14 chars (live) / 18 chars (Reveal) with pixel-width clamping; full titles are only exposed via slow native browser `<title>` tooltips.
  - Horizontal overflow gives no visual fade affordance.
  - Reveal SVG nodes are not linked to the chronological list below, do not highlight crossed articles between teams, and do not open Wikipedia directly on click.
  - Opponent trace titles already reveal to the finishing team (`ownTeam.finished_at_ms != null`) and to everyone in `REVEAL`.

---

## 3. New Behavior (Specification)

### 3.1 Balanced Late Joins (2-Team Mode)
- **Allowed Phases:** New players may join a `GameMode.TWO_TEAM` room in `LOBBY` (unassigned, existing behavior) OR in any active post-lobby phase: `TEAM_ASSIGNMENT`, `PAGE_PICK`, `COUNTDOWN`, `RACING`, `WINNER_DECLARED`, `FINISHED_CONTINUE`, and `REVEAL`.
- **Blocked Cases (Unchanged):**
  - `RoomPhase.ENDED` → rejected with `ROOM_ENDED`.
  - `GameMode.SOLO` once 1 player is present → rejected with `ROOM_FULL`.
  - Room at `settings.max_players_per_room` → rejected with `ROOM_FULL`.
  - Duplicate nickname (case-insensitive) or invalid nickname/token → rejected with existing error codes.
  - Existing `client_token` reconnecting → restores existing player & team seamlessly before late-join logic runs.
- **Team Assignment Rule (`_select_late_join_team`):**
  - Count connected players on Team A (`conn_a`) and Team B (`conn_b`).
  - If `conn_a < conn_b`, assign `TeamId.A`; if `conn_b < conn_a`, assign `TeamId.B`; if `conn_a == conn_b`, choose `TeamId.A` or `TeamId.B` uniformly at random via `secrets.randbelow(2)`.
- **Role & Driver Rule:**
  - Late joiner joins as Teammate Viewer by default (`driver_player_id` unchanged).
  - If the assigned team currently has no connected Driver (`driver_player_id is None` or the assigned driver is disconnected), promote the late joiner to `driver_player_id`.
- **Live Sync & Notification:**
  - Server immediately broadcasts updated `room_state` to existing players and calls `send_resync_to_player(room, player)` (sending `room_state` plus `own_article` when in `RACING`, `WINNER_DECLARED`, or `FINISHED_CONTINUE`).
  - Server broadcasts a non-blocking room event `{"type": "player_joined", "nickname": player.nickname, "team_id": team_id.value, "team_name": team.name}` to existing connected players so clients show a brief, calm toast (`"<Nickname> joined <Team Name>"`) and announce it to `#sr-live-announcer`.
  - During `TEAM_ASSIGNMENT`, late joiners appear immediately in their assigned team card and participate in any subsequent Host `Reshuffle Teams`. During `REVEAL`, late joiners view the Reveal results and participate automatically when the Host clicks `Play Again`.

### 3.2 Team Identity, Optional Meeting Link & Notes
- **Domain Model (`models.py`):**
  - Extend `TeamState` with `meeting_url: str | None = None` and `notes: str | None = None` (alongside existing `name: str`).
- **Validation (`room_manager.py`):**
  - `meeting_url`: trimmed; blank → `None`; max `500` chars; must parse via `urllib.parse.urlparse` with scheme strictly in `{"http", "https"}`, non-empty `netloc`, and no whitespace or ASCII control characters (`INVALID_TEAM_LINK`).
  - `notes`: trimmed, `\r\n`/`\r` normalized to `\n`, control chars (other than `\n`) stripped; blank → `None`; max `200` chars (`INVALID_TEAM_NOTES`).
  - Editing is strictly authorized for **Host only** and strictly in `GameMode.TWO_TEAM` + `RoomPhase.TEAM_ASSIGNMENT` (same guard as `rename_teams` and `confirm_teams`).
- **WebSocket Protocol (`main.py`, `room_manager.py`):**
  - Extend `host_rename_teams` and `host_confirm_teams` to accept optional `team_a_meeting_url`, `team_b_meeting_url`, `team_a_notes`, and `team_b_notes` in addition to `team_a_name` and `team_b_name` (fully backward-compatible when omitted).
- **Recipient-Scoped Privacy (`ws_manager.py`):**
  - In `project_room_state`, expose `meeting_url` and `notes` on a team object ONLY if `viewer.team_id == team_id` OR (`room.phase == RoomPhase.TEAM_ASSIGNMENT` and `viewer.is_host`). Otherwise both fields MUST be `None` so one team's private breakout call link and notes never reach the opposing team's browser.
  - On `play_again`, keep `name`, `meeting_url`, and `notes` on `TeamState` (Host can edit or clear them on the next `TEAM_ASSIGNMENT`).
- **UI (`room.html`, `app.js`, `styles.css`):**
  - **Team Assignment (`TEAM_ASSIGNMENT`):** Inside each team card, Host sees a collapsed-by-default `<details>` disclosure (`"Call link & notes (optional)"`) with URL input and notes textarea (and a subtle `"Saved"` badge in `<summary>` when non-empty). Non-Host players see no edit inputs; if their own team has a link or note set, they see a compact read-only preview chip.
  - **Page Pick (`PAGE_PICK`):** Hidden when empty; when own team has `meeting_url` and/or `notes`, displays a slim read-only info bar with clickable `Join Team Call ↗` (`target="_blank" rel="noopener noreferrer"`, client-side `https:`/`http:` scheme check before setting `href`) and plain-text notes.
  - **Race Workspace (`RACING`, `WINNER_DECLARED`, `FINISHED_CONTINUE`):** Zero edit controls. Hidden when empty. When own team has `meeting_url` and/or `notes`, displays a compact read-only HUD action in `.hud-left`: a slim `Call ↗` anchor when `meeting_url` is set, and a native `<details class="hud-team-notes">` popover chip (`Note`) when `notes` is set (closed by default, zero vertical HUD expansion).

### 3.3 Minimal Game Over Effects (Reveal Screen Only)
- **Trigger:** Plays **only** when transitioning into `RoomPhase.REVEAL` AND `state.winner_team_id != null` (both 2-Team wins and Solo finishes). Does NOT fire on time-expired no-winner Reveals, `WINNER_DECLARED`, `FINISHED_CONTINUE`, `ENDED`, or subsequent `room_state` refreshes while already on `REVEAL`.
- **Visuals (Zero Audio, CSP-Safe):**
  - Trophy badge (`🏆`, `aria-hidden="true"`) paired with `#reveal-headline`, plus `.is-victory` styling on `.reveal-header` with a single-shot subtle victory banner pulse.
  - Lightweight pure-CSS confetti burst (`#reveal-confetti`, `aria-hidden="true"`, `pointer-events: none`) containing 24 `<span class="confetti-piece">` elements styled strictly via stylesheet `:nth-child` rules (zero `.style` mutations in JS, zero `data:` URIs). Auto-clears active burst class after ~3.2s and resets cleanly when leaving Reveal.
  - Under `@media (prefers-reduced-motion: reduce)`, confetti is hidden (`display: none`) and motion animations are disabled while retaining the static trophy and crisp winner accent.

### 3.4 Trace View Improvements (No Pop-up Window)
- **Explicitly Excluded:** Clicking on the trace to open a static pop-up window.
- **Instant Hover/Focus Node Inspector:**
  - Every trace box (live `#minimap-own-box`, live `#minimap-opp-box`, and each `.reveal-tree-card`) includes a compact, zero-delay Node Inspector strip (`role="region"` / non-intrusive status strip) directly beneath the trace header/SVG.
  - Hovering (`pointerenter`) or focusing (`focusin`) any trace node updates the inspector immediately with:
    - **Full untruncated article title** (or `"Hidden article"` for unrevealed opponent nodes)
    - **Hop label** (`Start` or `Hop N`)
    - **Timing** (`entered_at_ms` formatted `MM:SS`, plus dwell duration when `left_at_ms != null`, e.g. `00:42 · 18s`)
    - **Status tag** (`Current`, `Path`, `Detour`, `Target`, `Crossed ✦`)
    - **Hint** (`Click to roll back` for interactive own ancestors; `Click to open on Wikipedia ↗` on Reveal)
  - When pointer/focus leaves the trace, the inspector defaults to showing the active/target node's full untruncated title (so full names are readable even without hovering).
  - Non-interactive labeled nodes in SVG receive `tabindex="0"` so keyboard users can inspect every node's full title and timing.
- **Opponent Trace Reveal:**
  - Confirmed end-to-end: opponent intermediate titles stay redacted (`None` / `?`) during active play until either the viewer's team finishes (`viewer_finished == True`) or the room enters `RoomPhase.REVEAL`, at which point all opponent trace nodes and inspector entries display full titles and Wikipedia links.
- **Crossed-Article Highlights on Reveal (2-Team Mode):**
  - On Reveal, compute canonical titles visited by both Team A and Team B (excluding `start_title` and `target_title`, normalized case-insensitively).
  - Highlight crossed nodes in both Reveal SVGs with a subtle amber crossing ring/accent, show a `Crossed ✦` tag in the inspector and on matching chronological list items, and display a concise `"Paths crossed at: …"` summary badge in the Reveal route header when crossings exist.
- **Horizontal Scroll Fade Hints:**
  - Track `scrollLeft` and `scrollWidth > clientWidth` on `.minimap-svg-host` and `.reveal-svg-host` wrappers via pure CSS classes (`.can-scroll-left`, `.can-scroll-right`) so subtle edge fade gradients signal off-screen trace nodes without clipping content or using inline styles.
- **Linked Hover & Clickable Reveal Nodes:**
  - On Reveal, hovering/focusing an SVG node applies `.is-linked-hover` to its matching `<li>` row in `.reveal-node-list` (and updates the inspector); hovering/focusing a `<li>` row applies `.is-linked-hover` to the matching SVG node (and updates the inspector).
  - Clicking (or pressing `Enter`/`Space` on) a Reveal SVG node opens its canonical English Wikipedia `source_url` in a new tab (`noopener,noreferrer`, scheme-validated `https://`).
  - Each Reveal chronological list row also displays dwell duration (`· 18s`) alongside entry timestamp when `left_at_ms != null`.

---

## 4. Tech Stack, Commands, Project Structure & Code Style

Inherits the V2 stack, commands, and code style from [002-v2-focused-ui-ux/SPEC.md](../002-v2-focused-ui-ux/SPEC.md) §4:
- **Test command:** `.venv/bin/pytest -q` (focused: `.venv/bin/pytest tests/test_room_manager.py -q`)
- **Lint & format:** `.venv/bin/ruff check src tests` and `.venv/bin/ruff format --check src tests`
- **JS syntax & CSP checks:** enforced via `tests/test_security.py` and `tests/test_api_and_ws.py`
- **Dev server:** `.venv/bin/uvicorn wiki_chase.main:app --host 127.0.0.1 --port 8000`
- **New modular frontend file:** `src/wiki_chase/static/js/celebration.js` (keeps `app.js` cleanly bounded and isolates Reveal celebration behavior).

---

## 5. Testing Strategy

- **Unit Tests (`tests/test_room_manager.py`):**
  - Late joins across `TEAM_ASSIGNMENT`, `PAGE_PICK`, `COUNTDOWN`, `RACING`, `WINNER_DECLARED`, `FINISHED_CONTINUE`, and `REVEAL`; deterministic balancing when unequal; statistical/both-branches check on tie; Viewer role default vs. auto-Driver promotion when assigned team has no connected Driver; rejection in `SOLO` and `ENDED`.
  - Team `meeting_url` and `notes` validation (valid `http`/`https`, rejection of `javascript:`/`data:`/whitespace/oversized URLs, notes trimming & length cap, non-Host & non-`TEAM_ASSIGNMENT` rejection, persistence across `play_again`).
- **Integration & Privacy Tests (`tests/test_api_and_ws.py`, `tests/test_security.py`):**
  - Late joiner over WebSocket during `RACING` immediately receives `room_state` + `own_article`, triggers `player_joined` broadcast, and still never receives opponent titles.
  - Recipient-scoped privacy: Team A never receives Team B's `meeting_url` or `notes` in `room_state` (except Host during `TEAM_ASSIGNMENT`).
  - DOM/ARIA contract: all new template IDs match JS `getElementById` references; zero `.style` mutations in JS; zero inline `style=` in templates; zero `data:` URIs in CSS; valid ES module syntax via `node --check`.
- **Real Browser Verification (`browser-testing-with-devtools`):**
  - Multi-tab live verification on localhost covering Team Assignment (rename + optional link/notes disclosure), mid-race late join (3rd tab joining during `RACING`, balanced team assignment, join toast, article sync), Trace hover/focus full-title inspector + scroll fades, and Reveal screen victory pulse/confetti + crossed-article highlights + linked hover + zero console errors.

---

## 6. Boundaries

- **Always:** Run TDD red-green-refactor per slice; obey strict CSP (zero `.style` in JS, zero inline `style=` in HTML, zero `data:` URIs in CSS); validate URLs server-side AND client-side (`http:`/`https:` only); keep Race UI uncluttered when optional fields are empty; run `pytest` and `ruff` before completing each slice.
- **Ask first:** Adding any new Python or JS dependency; changing deployment/infra/CSP policy; modifying shipped `001`–`004` specs.
- **Never:** Commit secrets; weaken or skip security tests; leak opponent titles or another team's private meeting link/notes; add edit inputs to the Race HUD; add audio effects or a trace pop-up window.

---

## 7. Success Criteria

1. A new player joining a 2-Team room in any phase from `TEAM_ASSIGNMENT` through `REVEAL` is assigned to the team with fewer connected players (or random on tie), receives immediate state + active article sync, becomes Viewer (or Driver only if that team has no connected Driver), and existing players see a subtle join toast; `SOLO` and `ENDED` rooms still reject late joins.
2. Host can optionally expand `"Call link & notes (optional)"` per team on `TEAM_ASSIGNMENT` to set a validated `http(s)` meeting URL and <=200-char note alongside team renaming; non-Hosts and post-`TEAM_ASSIGNMENT` edits are rejected; leaving them blank adds zero UI to `PAGE_PICK` or `RACING`; setting them shows read-only access only to that team's members.
3. Entering `REVEAL` with a winner displays a subtle animated trophy + winner banner pulse and single-shot CSS confetti burst (suppressed on `prefers-reduced-motion: reduce`, not re-triggered on subsequent `room_state` frames, zero audio, never shown on no-winner time-out or mid-race).
4. Both live and Reveal traces provide instant hover/focus full-title + hop + timing inspection without overlapping the SVG, scroll fade indicators on overflow, opponent trace reveal on finish/Reveal, crossed-article highlights on Reveal, linked SVG↔list hover, and clickable Reveal Wikipedia nodes.
5. Full `pytest` suite, `ruff check`/`ruff format`, security/CSP tests, and live Chrome DevTools browser verification pass with zero console errors.

---

## 8. Out of Scope (Deferred)

- Clicking a Trace to open a static pop-up window (explicitly skipped by user).
- Editing team names/links/notes by non-Host players or during `PAGE_PICK`/`RACING`.
- Victory audio/sound effects or mid-race fireworks during `WINNER_DECLARED`/`FINISHED_CONTINUE`.
- Multi-line untruncated text baked directly into SVG graph columns.
- Other backlog items (`Host Disconnect Grace Period`, `Identical Canonical Picks`, `Mid-Race Forfeit`, `Timeline Replay`, `Generative AI`, `Multi-Instance Scaling`).
