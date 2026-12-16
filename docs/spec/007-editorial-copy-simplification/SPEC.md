# Spec: Editorial Copy Simplification — V1

Source intent: [docs/intent/editorial-copy-simplification.md](../../intent/editorial-copy-simplification.md)  
Source idea: [docs/ideas/editorial-copy-simplification.md](../../ideas/editorial-copy-simplification.md)

## Objective

Simplify and humanize all player-facing copy across Wiki Chase using a **Split-Register Editorial** voice:
- **Static chrome (Wikipedia Editorial):** Calm, understated, plain English. Delete decorative taglines, marketing subtitles, and redundant kickers. Translate developer jargon (`nodes`, `rollbacks`, `abandoned dead-end branch`, `outgoing destinations`, `Full Unblurred Reveal`) into everyday words.
- **Live game moments (Lively Pulse):** Keep light, natural game energy for mode names (`Team race` / `Solo run`), countdown, live alerts, winner banners, and post-game awards—without cheesy hype or doubled prefixes.
- **First-timer guidance:** Preserve concise, plain-English guidance wherever a player joining via invite link could pause (access gate, lobby waiting, Driver pick note, validation/error states).

## Tech Stack

- Python 3.12+, FastAPI, Jinja2 templates (`src/wiki_chase/templates/`)
- Vanilla ES modules (`src/wiki_chase/static/js/`)
- Pytest (`tests/`) and Ruff (`ruff check`)

## Commands

- Test: `.venv/bin/pytest -q`
- Lint: `.venv/bin/ruff check src tests`

## Project Structure

- `src/wiki_chase/templates/` — `index.html`, `access_gate.html`, `room.html`
- `src/wiki_chase/awards.py` — Post-game award titles and detail strings
- `src/wiki_chase/room_manager.py` — Live `DramaAlert` messages
- `src/wiki_chase/static/js/` — `app.js`, `race.js`, `trace.js`, `link_nav.js`, `landing.js`, `previews.js`
- `tests/` — Pytest unit and integration tests

## Copy Rules & Style

1. **Preserve core game vocabulary:** Keep `Driver`, `Viewer`, `hops`, `Trace`, `moves`, and `back`.
2. **Delete decorative fluff:** Remove `#hero-heading` ("Navigate from Start to Target—one blue link at a time."), `.brand-subtitle` ("Tactical Wikipedia Link Racing" / "Head-to-Head Wikipedia Link Racing"), the landing `"Live English Wikipedia"` pill, and redundant `.stage-kicker` labels where the heading already states the action.
3. **Eliminate developer jargon in player-facing text:**
   - `abandoned dead-end branch: N nodes` → `N pages down a dead end` (singular `1 page`)
   - `Highest rollback count: N rollbacks` → `Went back N times` (singular `1 time`)
   - `dead-end nodes` → `dead ends`
   - `outgoing destinations` → `links`
   - `Click to roll back` / `Roll back to X` → `Click to go back` / `Go back to X`
   - `Rolled-back dead end` / `Rolled-back detour` → `Dead end` / `Detour`
   - `Hover or focus a node for full article name and timing` → `Hover or focus a page for details`
   - `Full Unblurred Reveal` → `Results`
4. **Deduplicate repeated labels and alert prefixes:**
   - Remove repeated `"Paths Crossed · Paths Crossed! ..."` and `"Match Point · Match Point! ..."` toast prefixes (`race.js` / `room_manager.py`).
   - Avoid repeating "Secret" in both kicker and heading on Page Pick.
5. **Preserve all DOM IDs, ARIA roles/attributes, and JS hooks** for elements that remain active so no behavior or accessibility feature regresses.

## Testing Strategy

- Run `.venv/bin/pytest -q` after every slice.
- Add/update tests in `tests/test_awards.py`, `tests/test_room_manager.py`, and `tests/test_api_and_ws.py` to assert:
  - Award detail strings use plain English (no `nodes` or `rollback`).
  - Drama alerts do not contain redundant phrasing and use plain wording.
  - Landing, access gate, and room HTML omit removed marketing taglines while preserving essential controls and attribution.
- Run `.venv/bin/ruff check src tests` before committing.

## Boundaries

- **Always:** Keep existing DOM IDs needed by JS intact; preserve Wikipedia CC BY-SA 4.0 attribution; preserve core game terms (`Driver`, `hops`, `Trace`, `moves`, `back`); verify tests and lint pass on each slice.
- **Ask first:** Changing game mechanics, CSS layout systems, or internal API/WebSocket payload schemas.
- **Never:** Modify `docs/BACKLOG.md` (user's unrelated working-tree edits), commit secrets, or drop accessibility landmarks/labels.

## Success Criteria

- [ ] No marketing taglines (`one blue link at a time`, `Tactical Wikipedia Link Racing`, `Head-to-Head Wikipedia Link Racing`, `Full Unblurred Reveal`) remain in templates or JS.
- [ ] No developer jargon (`dead-end nodes`, `rollback count`, `abandoned dead-end branch`, `outgoing destinations`, `rolled back`) remains in player-visible copy.
- [ ] Live drama toasts never repeat their own prefix (`Paths Crossed · Paths Crossed!`, `Match Point · Match Point!`).
- [ ] Core terms (`Driver`, `hops`, `Trace`, `moves`, `back`), first-timer guidance, and Wikipedia attribution are preserved.
- [ ] Full test suite (`.venv/bin/pytest -q`) and linter (`.venv/bin/ruff check src tests`) pass cleanly.

## Out of Scope (Deferred)

- Redesigning CSS layouts or adding new onboarding UI components.
- Renaming internal Python/JS variables or WebSocket event types (`rollback`, `dead_end`, `nodes`).
- Adding new game modes or features.
