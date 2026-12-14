# Implementation Plan: Group-Play Polish (V3)

Source spec: [docs/spec/005-group-play-polish/SPEC.md](./SPEC.md)

## Overview

Implement four vertical slices across the Wiki Chase backend (`models.py`, `room_manager.py`, `ws_manager.py`, `main.py`) and frontend (`room.html`, `styles.css`, `app.js`, `race.js`, `trace.js`, plus a new focused `celebration.js` module), driven strictly by TDD (red-green-refactor) and verified end-to-end in a real browser via Chrome DevTools.

## Architecture Decisions

1. **Backward-Compatible `join_room` + Meta Helper:** Keep `RoomManager.join_room(...) -> Player` signature untouched for all existing callers/tests, backed by `join_room_with_meta(...) -> tuple[Player, bool]` so `main.py` knows unambiguously when a newcomer late-joined an active 2-Team phase and can broadcast `player_joined`.
2. **Balanced Late-Join Team Selection:** Count connected players on `TeamId.A` vs `TeamId.B`; pick the smaller connected team, or flip a CSPRNG coin (`secrets.randbelow(2)`) on tie. Promote the newcomer to Driver only if their assigned team currently has no connected Driver.
3. **Host-Only Team Details Extended on Existing WS Actions:** Extend `TeamState` (`meeting_url`, `notes`) and existing `rename_teams` / `confirm_teams` methods + `host_rename_teams` / `host_confirm_teams` WebSocket messages with optional link/note fields—zero protocol fragmentation, full backward compatibility, and strict recipient-scoped projection in `ws_manager.py` so one team never sees the other team's private meeting URL or notes.
4. **Zero-`.style` CSP-Safe Celebration Module (`celebration.js`):** Extract Reveal victory effects (trophy banner pulse + 24-piece pure-CSS `:nth-child` confetti burst) into `static/js/celebration.js` so `app.js` stays well-bounded, zero `.style` mutations occur, and `@media (prefers-reduced-motion: reduce)` cleanly suppresses motion.
5. **Instant Docked Trace Node Inspector + Scroll Fades + Reveal Crossings (`trace.js`):** Keep the zero-overlap SVG geometry intact while adding a docked instant Node Inspector strip (zero `.style`, never clips inside `overflow-x: auto`, works on hover AND keyboard focus), CSS class-driven horizontal scroll fade hints, crossed-article highlights on Reveal, linked SVG↔list hover, dwell-time readouts, and clickable Reveal Wikipedia nodes.

## Dependency Graph

```text
Slice 1: Balanced Late Joins
  room_manager.py (join_room_with_meta, _select_late_join_team)
    └─→ ws_manager.py (broadcast_player_joined)
          └─→ main.py (emit player_joined on late join)
                └─→ race.js + app.js + styles.css (subtle join toast + Join Game copy)

Slice 2: Optional Team Meeting Link & Notes
  models.py (TeamState.meeting_url, notes)
    └─→ room_manager.py (URL & notes normalization/validation in rename_teams & confirm_teams)
          └─→ ws_manager.py (recipient-scoped privacy projection)
                └─→ main.py (forward optional fields on host_rename_teams / host_confirm_teams)
                      └─→ room.html + app.js + styles.css (collapsed Host <details>, read-only Page Pick & Race HUD chips)

Slice 3: Minimal Reveal Victory Effects
  room.html + styles.css (trophy badge, .reveal-confetti, keyframes, reduced-motion)
    └─→ celebration.js (single-shot trigger & cleanup)
          └─→ app.js (fire once on transition into REVEAL with winner)

Slice 4: Trace View Improvements
  trace.js (node inspector bar, dwell time, scroll fade observer, Reveal crossed highlights, linked hover, clickable Reveal nodes)
    └─→ room.html + app.js + styles.css (inspector slots, scroll fade wrappers, crossing summary & styles)
```

## Task List

### Phase 1: Late Joins (Vertical Slice 1)
- [ ] Task 1: Backend balanced late-join logic & `player_joined` WS broadcast (TDD)
- [ ] Task 2: Frontend late-join toast & Join Gate copy

### Checkpoint 1: Late Joins Verified
- [ ] Focused unit + WS tests pass; `ruff` clean

### Phase 2: Team Link & Notes (Vertical Slice 2)
- [ ] Task 3: Backend `TeamState` link/notes validation, Host-only updates & recipient-scoped privacy projection (TDD)
- [ ] Task 4: Frontend collapsed Host link/notes disclosure & read-only Page Pick / Race HUD chips

### Checkpoint 2: Team Link & Notes Verified
- [ ] Unit + privacy + DOM contract + CSP tests pass; `ruff` clean

### Phase 3: Reveal Effects & Trace View Improvements (Vertical Slices 3 & 4)
- [ ] Task 5: Minimal Reveal victory effects (`celebration.js`, trophy pulse, CSS confetti, reduced-motion)
- [ ] Task 6: Upgraded Trace view (instant full-title/timing inspector, scroll fades, Reveal crossings, linked hover, clickable nodes)

### Checkpoint 3: Full Suite & Real Browser Verification
- [ ] Full `pytest`, `ruff`, security/CSP, and ES syntax checks pass
- [ ] Live Chrome DevTools browser verification across all 4 features with zero console errors

### Phase 4: Simplification, Code Review & Documentation
- [ ] Task 7: Code simplification pass, five-axis code review, mutation spot-check, and `docs/BACKLOG.md` / `docs/spec/` updates

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| CSP security test forbids any `.style` access in `*.js` and any `style=` in templates | High (breaks security suite) | Use pure CSS class toggles, stylesheet `:nth-child` confetti rules, and docked HTML/SVG attributes — zero `.style` anywhere |
| `javascript:` or malformed meeting URL could create XSS or broken link | High (security) | Enforce `urlparse` scheme in `{"http", "https"}` + non-empty `netloc` + no whitespace on server AND double-check scheme on client before setting `a.href` |
| Private team meeting URL / notes leaking to opposing team in `room_state` | High (privacy) | Restrict `meeting_url` and `notes` in `project_room_state` to `viewer.team_id == team_id` (or Host during `TEAM_ASSIGNMENT`), covered by explicit WS privacy test |
| Late joiner during `TEAM_ASSIGNMENT` or `RACING` missing active article or breaking existing V1 "no late join" test | Med | Update existing `test_lobby_team_split_no_late_join_and_reshuffle` cleanly to test the new balanced late-join contract and verify `send_resync_to_player` delivers `own_article` |
| Confetti re-firing on every `room_state` update while on `REVEAL` (e.g., if a late joiner joins during `REVEAL`) | Med | Fire `celebration.trigger()` ONLY when `phaseChanged && msg.phase === "REVEAL" && msg.winner_team_id` |
| `app.js` file size (>1000 lines) growing unwieldy | Med | Extract `celebration.js` and keep trace inspector / linked-hover logic inside `trace.js` |
