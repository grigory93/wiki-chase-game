# Tasks 008: UI Clarity & Target-Word Matches

- [x] **Task 1: Docs & Setup** — Create intent, spec, plan, tasks, and register iteration 008 in `docs/spec/README.md`.
- [x] **Task 2: Lobby Hint, Player Identity & Driver Pick UI** — Update `room.html`, `app.js`, and `styles.css` for:
  - Dynamic `#lobby-hint` (hide for guests when >= 2 players; ready prompt for host).
  - `#header-player-pill` in `.room-brand-bar` and `(you)` self tag on player chips.
  - Driver badge + prompt on Page Pick and named Driver note for Viewers.
- [x] **Task 3: Broadcast Driver Draft Pick** — Add `draft_pick_title` to `TeamState`, `set_draft_pick` to `RoomManager` (team-private serialization), `pick_draft` WS handler in `ws.py`, and Driver/Viewer draft sync in `app.js`.
- [x] **Task 4: Target-Word Matching & Matches Tab** — Implement `target_matches.js` (word parsing, stop-word filtering, CSS Custom Highlight API + `<mark>` fallback, Prev/Next occurrence jumping), add `Page Links` / `Matches` accessible tablist to `room.html` and `link_nav.js`, wire into `race.js` and `app.js`, and style in `styles.css`.
- [x] **Task 5: Tests & Verification** — Add backend tests for `pick_draft` (privacy, permissions, clearing on lock) and run `.venv/bin/pytest`, `.venv/bin/ruff check src tests`, and `node --check`.
