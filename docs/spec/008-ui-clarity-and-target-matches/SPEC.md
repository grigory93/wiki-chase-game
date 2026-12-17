# Spec 008: UI Clarity & Target-Word Matches

**Status:** Complete
**Intent:** [ui-clarity-and-target-matches.md](../../intent/ui-clarity-and-target-matches.md)

## 1. Goals

1. Eliminate contradictory lobby waiting text once 2+ connected players are present.
2. Make every player's own identity (`nickname`, `(you)`) immediately visible in the room header and roster lists.
3. Make Driver vs. Viewer roles unmistakable during Secret Page Pick and let teammates see the Driver's live unlocked draft pick (read-only) before Lock In.
4. Help players scan Wikipedia articles for Target title words via automatic whole-word highlighting and a new `"Matches"` tab in the left race sidebar.

## 2. Detailed Behavior & Acceptance Criteria

### 2.1 Lobby Waiting Hint (Tasks 1 & 2)
- In `LOBBY` phase (`connectedCount < 2`):
  - `#lobby-hint` is visible and displays `"Waiting for at least 2 players."`.
- In `LOBBY` phase (`connectedCount >= 2`):
  - For guests (`!state.self.is_host`): `#lobby-hint` is `hidden = true` (only `#lobby-waiting-host` `"Waiting for the host to assign teams…"` is shown).
  - For the host (`state.self.is_host`): `#lobby-hint` is visible and displays `"Ready — assign teams when everyone's in."`.

### 2.2 Player Identity Designation (Task 3)
- Header `.room-brand-bar`:
  - Add a `#header-player-pill` pill next to the Room code pill showing the signed-in player's nickname (hidden before join / when nickname is unknown).
  - Automatically hidden during `race` view (along with `.room-brand-bar`), visible across `lobby`, `pick`, `countdown`, `reveal`, and `ended`.
- Player chips (`createPlayerChip`):
  - When `player.player_id === state.self.player_id`, mark the chip with a subtle `(you)` tag (`tag-badge tag-self`) and `.is-self` styling so players immediately spot themselves in Lobby and Team Assignment rosters.

### 2.3 Driver Designation on Page Pick (Task 4)
- In `PAGE_PICK` (2-Team mode):
  - When `state.self.is_driver` is true:
    - Display a `Driver` badge next to `#pick-kicker` (or in the pick header) and show `#pick-role-prompt` with `"You're the Driver — pick and lock in your team's secret article."`.
  - When `state.self.is_driver` is false:
    - Hide the Driver badge; show `#pick-viewer-note` naming the team's Driver when known: `"Waiting for <DriverNickname> (Driver) to pick and lock in."` (fallback: `"Your team's Driver locks in the pick."`).
- In Solo mode, hide 2-team Driver/Viewer prompts.

### 2.4 Broadcast Driver's Draft Pick to Teammates (Task 5)
- New WebSocket client message: `{ type: "pick_draft", title: "<string>" }` (empty string clears the draft).
  - Validated server-side in `RoomManager.set_draft_pick(room_code, player_id, title)`:
    - Must be in `PAGE_PICK` phase and `TWO_TEAM` mode.
    - Caller must be the team's current `driver_player_id`.
    - Ignored/rejected if team has already locked in (`picked_canonical_title is not None`).
    - Normalizes/trims `title` (max 200 chars); stores on `TeamState.draft_pick_title` (cleared on `lock_pick`, `confirm_teams`, `play_again`, or team reset).
  - Broadcasts updated `room_state` **to teammates only** (or via existing per-player `serialize_room_state`, where `draft_pick_title` is only populated for `own_team_id` and `None` for the rival team!).
    - Wait: using `serialize_room_state` with team-private `draft_pick_title` (just like `picked_display_title` is already team-private!) also means late joiners / reconnecting teammates immediately see the current draft pick!
- Client behavior:
  - Driver sends `pick_draft` when:
    1. Clicking `Random` (immediately when random title arrives).
    2. Selecting an item from the autocomplete combobox.
    3. Typing in `#pick-search-input` (debounced ~300ms, and cleared if emptied).
  - Teammate Viewers (`!canPick`):
    - When `ownTeam.draft_pick_title` is non-empty and not yet locked in:
      - Populate the read-only `#pick-search-input` value with `ownTeam.draft_pick_title` and display a subtle read-only status + trigger `pickPreviews.showForTitle(ownTeam.draft_pick_title)` so teammates see the same Wikipedia preview card as the Driver.
    - When `ownTeam.draft_pick_title` is empty and not locked in:
      - Clear `#pick-search-input` and reset `pickPreviews`.

### 2.5 Target-Word Highlighting & "Matches" Sidebar Tab (Task 6)
- **Word Parsing (`parseTargetWords(targetTitle)`):**
  - Splits `targetTitle` on non-alphanumeric Unicode word separators (whitespace, hyphens, punctuation, parentheses, etc.) using `[\p{L}\p{N}]+` (Unicode-aware).
  - Lowercases and deduplicates in order of appearance.
  - Excludes common English stop words: `the`, `of`, `in`, `a`, `an`, `and`, `to`, `for`, `on`, `at`, `by`, `with`, `from`, `as`, `is`, `or`, `be`, `this`, `that`, `it`, `are`, `was`, `were`.
  - Fallback: if all parsed tokens were stop words (e.g., an article titled `"It"`), keep the original deduplicated tokens so the feature still works.
- **Exact Whole-Word Matching:**
  - Case-insensitive whole-word matching across all text nodes inside `#own-article-body` (both plain prose and text inside `<a>` links), skipping script/style/non-visible elements.
  - Word boundaries check that characters immediately before and after the match are not Unicode letters/numbers (`\p{L}|\p{N}`).
- **Highlighting Engine:**
  - Primary: **CSS Custom Highlight API** (`CSS.highlights` + `Highlight` + `Range` via `TreeWalker`) — zero DOM mutation, zero interference with link click handlers or badges.
  - Palette: 6 distinct subtle editorial pastel highlight slots (`target-word-0` through `target-word-5`, cycling if >6 words), each meeting WCAG AA text contrast (>= 4.5:1) plus a subtle `text-decoration: underline` cue (WCAG 1.4.1 / 1.4.11).
  - Active jumped-to occurrence uses a higher-priority `target-match-active` highlight (`priority = 2`) with stronger visual emphasis.
  - Fallback (when `CSS.highlights` is unavailable): non-destructive `<mark class="target-word-mark target-word-color-N">` text-node wrapping that preserves link `<a>` elements and unwraps cleanly on re-render/toggle.
- **Sidebar Tabs (`Page Links` | `Matches`):**
  - Convert `#link-nav-panel` header into an accessible `role="tablist"` with two `<button role="tab">` tabs:
    - `Page Links` (with existing link count pill `#link-nav-summary`)
    - `Matches` (with total active match count pill `#matches-nav-summary`)
  - Keyboard support: Left/Right/Home/End arrow keys switch tabs with roving `tabindex` and `aria-selected`; visual underline via `::after` border (not color alone).
  - Collapse-all / Expand-all section buttons appear only when `Page Links` tab is active.
  - Expand rail (`#btn-expand-links`) stays clean and reopens whichever tab was active.
- **"Matches" Tab Panel Content:**
  - Header note showing the Target title and a quick `All on` / `All off` toggle when 2+ words exist.
  - One row per parsed target word:
    - Color swatch matching its highlight color.
    - Checkbox / toggle switch (ON by default) to include/exclude highlighting for that word. Toggling persists across article hops within the same match and resets when a new match / new target starts.
    - Word label + current-page occurrence count badge (e.g. `4`, muted `0` when no matches on this page).
    - Prev (`↑`) and Next (`↓`) buttons (enabled when the word is toggled ON and has >= 1 match on this page) to scroll smoothly inside `#own-scroll` to the previous/next occurrence and pulse/highlight it as the active match (`1/4`, `2/4`, etc.).
  - Empty state when the current page has 0 matches across all target words (still shows the word toggles with `0` counts so players know what words are being tracked).

## 3. Non-Functional Requirements
- Works in both 2-Team Race and Solo Run.
- Preserves strict CSP (no inline scripts or inline `style="..."` attributes).
- Passes `.venv/bin/pytest`, `.venv/bin/ruff check src tests`, and `node --check`.
