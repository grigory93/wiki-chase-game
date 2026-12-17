# Plan 008: UI Clarity & Target-Word Matches

## Architecture & Module Breakdown

### 1. Backend (`models.py`, `room_manager.py`, `ws.py`)
- **`models.py`**:
  - Add `draft_pick_title: str | None = None` to `TeamState`.
- **`room_manager.py`**:
  - Add `set_draft_pick(self, room_code: str, player_id: str, title: str) -> tuple[Room, TeamId]` validating `PAGE_PICK` phase, `TWO_TEAM` mode, driver role, not already locked, trimming and clamping to 200 chars (empty string -> `None`).
  - Clear `draft_pick_title = None` in `confirm_teams`, `submit_pick`, `play_again`, and `_split_players_randomly`.
  - In `serialize_room_state`: include `"draft_pick_title": team.draft_pick_title if is_own_team else None` in each serialized team object (matching the exact privacy boundary of `picked_display_title`).
- **`ws.py`**:
  - Handle `msg_type == "pick_draft"`: call `room_manager.set_draft_pick(room_code, player_id, str(msg.get("title") or ""))` and broadcast `room_state` to teammates (or room — `serialize_room_state` already redacts it for the rival team, and broadcasting only to teammates avoids unnecessary rival renders).

### 2. Lobby, Header Identity & Page Pick (`room.html`, `app.js`, `previews.js`, `styles.css`)
- **`room.html`**:
  - Add `<span class="brand-pill brand-player-pill" id="header-player-pill" hidden></span>` inside `.room-brand-bar .brand`.
  - In `#view-pick`, add a Driver role indicator badge (`#pick-driver-badge`) and Driver action prompt (`#pick-driver-prompt`) alongside `#pick-viewer-note`.
- **`app.js`**:
  - Update `#header-player-pill` whenever `renderRoomState` runs (`state.self.nickname`).
  - Update `createPlayerChip(player, { isDriver, isSelf })` to add a `(you)` badge and `.is-self` class when `isSelf` is true.
  - Update `renderLobby(state)`: dynamically control `#lobby-hint` based on `connectedCount` and `state.self.is_host`.
  - Update `renderPagePick(state)`:
    - Toggle `#pick-driver-badge` and `#pick-driver-prompt` for Driver.
    - Populate `#pick-viewer-note` with the Driver's nickname for Viewers.
    - Sync read-only `ownTeam.draft_pick_title` for Viewers into `#pick-search-input` and `pickPreviews`.
  - Send `pick_draft` WebSocket messages from Driver on Random click, combobox selection, and debounced `#pick-search-input` input.

### 3. Target-Word Highlighting & Matches Tab (`target_matches.js`, `link_nav.js`, `race.js`, `room.html`, `styles.css`)
- **New module `src/wiki_chase/static/js/target_matches.js`**:
  - `parseTargetWords(targetTitle)`: Unicode token split + stop-word exclusion with empty-result fallback.
  - `TargetMatchesController`:
    - Manages target title, per-word enabled state (defaults to `true`, persists across article hops within the same match, resets when target changes or `reset()` is called).
    - Indexes text nodes in `#own-article-body` via `TreeWalker` on each new article render and finds exact case-insensitive whole-word `Range` matches per word.
    - Applies highlights via `CSS.highlights` (`target-word-0`..`target-word-5`, plus `target-match-active` with `priority = 2`), with a clean `<mark>` fallback when `CSS.highlights` is absent.
    - Renders the `"Matches"` tab panel: word list with color swatch, checkbox toggle, match count, Prev/Next occurrence navigation buttons, `All on`/`All off` button, and updates `#matches-nav-summary`.
    - Scrolls `#own-scroll` smoothly to any active occurrence using `Range.getBoundingClientRect()` (or `<mark>` element in fallback mode) and announces position via `#sr-live-announcer`.
- **`room.html` & `link_nav.js`**:
  - Replace the static `Page Links` header title with a 2-tab `role="tablist"` (`Page Links` | `Matches`) and wrap the two panels in `role="tabpanel"` containers (`#link-nav-panel-links` and `#link-nav-panel-matches`).
  - Add accessible tab switching (click + ArrowLeft/ArrowRight/Home/End) in `LinkNavigator`, hiding the section Expand All / Collapse All buttons when the `Matches` tab is active.
- **`race.js` & `app.js`**:
  - Pass `targetTitle` into `raceView.syncTeamContext(...)` (or `raceView.setTargetTitle(state.target_title)`).
  - Call `targetMatches.indexArticle()` right after `renderOwnArticle` populates `#own-article-body`, and `targetMatches.reset()` in `raceView.reset()`.
- **`styles.css`**:
  - Styles for `.brand-player-pill`, `.tag-self`, `.pick-driver-badge`, sidebar tabs (`.sidebar-tabs`, `[role="tab"][aria-selected="true"]::after`), `.matches-panel` rows/controls/swatches, and `::highlight(target-word-0..5)` + `::highlight(target-match-active)` + `.target-word-mark` fallback.

## Risks & Mitigations
- **CSP compliance:** Zero inline styles; all highlight colors live in `styles.css` via `::highlight(target-word-N)` and `.match-swatch-N`.
- **Stale `CSS.highlights` on navigation/phase exit:** Always clear all registered `target-word-*` and `target-match-active` highlights on `reset()` and before re-indexing.
- **Draft pick race on Lock In:** Server ignores `pick_draft` once `picked_canonical_title` is set; client clears debounce timer on Lock In click.
