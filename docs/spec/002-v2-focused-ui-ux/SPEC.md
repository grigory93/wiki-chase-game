# Spec Delta: Wiki Chase Focused Game UI/UX Redesign — V2

**Iteration:** `002-v2-focused-ui-ux`  
**Status:** implemented  
**Base Spec:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md)  
**Confirmed Intent:** [docs/intent/v2-focused-ui-ux.md](../../intent/v2-focused-ui-ux.md)

---

## 1. Objective

Transform **Wiki Chase** from a crowded, primitive split-screen prototype into an appealing, simplified, and aesthetically pleasant competitive Wikipedia link-racing game across all screens (**Landing**, **Join Gate**, **Lobby & Team Assignment**, **Secret Page Pick**, **Countdown**, **Race Workspace**, **Post-Game Reveal**, and **Match Ended**).

### Core Goals
1. **Elevated Editorial-Game Visual System:** Frame a comfortable, high-contrast warm-paper reading canvas inside a crisp dark-ink competitive game shell with refined typography, tabular timers, tactile interactive controls, and subtle motion—eliminating the flat prototype look without resorting to generic "AI purple gradients" or tiring dark-mode prose.
2. **Eliminate Opponent Split-Screen & Backend Redaction Plumbing:** Remove the 50% right-hand opponent obfuscated prose pane completely, along with server-side `opponent_html` generation and `opponent_article`, `opponent_scroll`, and `opponent_click_flash` WebSocket traffic. Track opponent progress strictly via their **live hidden-title branching trace** and **non-blocking drama alerts**.
3. **Non-Overlapping Directional Trace & Direct Ancestor Rollback:** Render branching trace graphs (both live and post-game Reveal) with midpoint-gutter orthogonal-rounded git-style branch tracks, explicit directional arrowheads (`▶`), strict column-parity above/below label bands, and pixel-width label clamping so edges and arrows **never** cross or obscure page names. Make strict ancestor nodes in **Your Team Trace** directly clickable (and keyboard-activatable with `32×32px` hit targets) to roll back, replacing the redundant breadcrumb bar.
4. **Decluttered, High-Efficiency Race Chrome (100% Functionality Preserved):** Consolidate V1's four stacked horizontal chrome bands (`race-hud`, `minimap-panel`, `pane-toolbar`, `breadcrumb-bar`) into **one compact responsive top HUD** and **one collapsible dual-trace strip**, dedicating maximum viewport space to gameplay while keeping `← Back`, ancestor rollback, `Start → Target` route, per-team timers & hop/move/rollback stats, time-cap badge, Driver role & handoff, drama alerts, Wikipedia attribution, and runner-up Continue/Reveal choices.
5. **Game-First Left-Hand Section-Grouped Link Navigator:** Parse each sanitized Wikipedia article's eligible non-empty, non-self `ns=0` links into a dedicated left-hand sidebar grouped by article section (`Overview` for lead prose, `Quick Facts` for lead infobox links when present, followed by body `<h2>` sections). Players can:
   - **Click a link item** (as active Driver) to **hop immediately** to that Wikipedia article; and
   - **Click the inline Locate control** (or click the item when in read-only Teammate Viewer mode) to **scroll the article reader container to that link and highlight/pulse it in context**—eliminating tedious wall-of-text scanning while deliberately excluding any keyword search/filter input so link discovery remains tactical.

---

## 2. Current Behavior (V1 Baseline)

Refer to [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md) §1, §4, §5, and §7:
- **Split-Screen Layout (§4.1–§4.2):** Desktop race view divides the viewport 50/50 between `#own-pane` and `#opp-pane` (displaying server-redacted opponent HTML with blurred `█` pills, striped image placeholders, opponent scroll mirroring, and link click flashes).
- **Stacked Chrome (§4.1):** Four separate horizontal bars stack above the article (`race-hud`, `minimap-panel`, `pane-toolbar`, `breadcrumb-bar`), leaving cramped reading space where floating 260px infoboxes consume nearly half of the 50%-wide pane.
- **Overlapping Trace Labels (`trace.js`):** SVG node titles render inline to the right of each circle (`x = cx + r + 5, y = cy + 4`) directly on top of horizontal outgoing path strokes (`y = cy`), and edges lack directional arrowheads.
- **Article Link Discovery:** Players must manually scroll and visually scan the entire rendered HTML prose to spot clickable blue links.
- **Visual Styling (`styles.css`):** Flat beige boxes, unstyled native radio/select inputs, minimal hierarchy, and raw text counters across Landing, Lobby, Pick, Race, and Reveal views.

---

## 3. New Behavior (V2 Specification)

### 3.1 Visual Design System ("Elevated Editorial Game") & CSP-Safe Tokens
- **Two-Tier Surface Hierarchy (WCAG 2.2 AA Contrast Verified):**
  - **Game Shell Chrome (Dark Slate Ink):** Used for the site brand bar, compact Race HUD, active game badges, and high-contrast scoreboard pills (`#0f172a` primary chrome / `#1e293b` elevated chrome, `#f8fafc` primary text `>= 14:1`, `#cbd5e1` secondary text `>= 8.8:1`, `#94a3b8` muted labels `>= 5.7:1` on `#1e293b` — all exceeding WCAG 2.2 AA `4.5:1`).
  - **Reading & Stage Canvas (Warm Editorial Paper):** Used for stage backdrops (`#f3f1eb`), elevated cards (`#ffffff`), sidebar surface (`#f8f7f3`), and the Wikipedia article reader (`#fdfcf9` with `#14181f` primary ink `>= 15:1` and `#475569` secondary text `>= 7.0:1`).
- **Team & Semantic Identity (Never Color Alone, AA Contrast Verified):**
  - **Team A (Cobalt):** `#1d4ed8` (`6.70:1` with `#ffffff` badge text; `6.24:1` on `#f8f7f3`) on light surfaces, and `#93c5fd` (`8.59:1` on `#0f172a`) on dark chrome—always paired with team name & badge text.
  - **Team B (Terracotta):** `#c2410c` (`5.18:1` with `#ffffff` badge text; `4.83:1` on `#f8f7f3`) on light surfaces, and `#fdba74` (`9.92:1` on `#0f172a`) on dark chrome—always paired with team name & badge text.
  - **Target Goal:** High-contrast amber pill (`#fef3c7` background, `#92400e` text `6.37:1` on light; `#451a03` / `#fde68a` on dark chrome) with target glyph (`◎`) and `"Target"` label.
  - **Dead-End Nodes & Edges:** Muted slate node fill (`#e5e7eb`), `#4b5563` node stroke, `#6b7280` dashed branch connector (`4.83:1` on `#ffffff`, exceeding SC 1.4.11 `3:1` graphical contrast), `#4b5563` label fill (`6.78:1` on `#f3f1eb`, exceeding SC 1.4.3 `4.5:1` text contrast), and explicit `×` cross glyph inside the node circle.
- **Strict CSP Compliance (`img-src 'self' https://upload.wikimedia.org; style-src 'self'`):**
  - Zero `data:` URIs in CSS (no `url("data:image/svg+xml,...")`).
  - Zero inline `style="..."` attributes in HTML templates, sanitized HTML, or dynamically constructed DOM/SVG elements.
- **Typography, Numeric Stability & Motion:**
  - Editorial serif (`"Linux Libertine", Charter, Georgia, serif`) for brand wordmark, stage headlines, and Wikipedia `h1`/`h2` headings; clean system UI sans-serif for controls, HUD, trace labels, and Left Link Navigator; `font-variant-numeric: tabular-nums` on all timers, countdown digits, hop badges, and section link counts.
  - `@media (prefers-reduced-motion: reduce)` disables smooth-scroll animations and CSS keyframe pulses.

### 3.2 Screen-by-Screen UX Redesign
1. **Landing (`/`):**
   - Crisp dark-ink brand header + hero section with a 3-step visual game loop strip (`1. Pick Articles` → `2. Reveal Route` → `3. Race Blue Links`).
   - Responsive two-column card grid (`grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr))` so `320px` viewports never overflow horizontally).
   - Tactile mode-selector radio cards for **2-Team Race** and **Solo Time-Trial** (copy updated to describe the focused single-article workspace, section link navigator, and hidden-title opponent trace), match time limit selector, and **Join Room** card with uppercase monospaced room code input.
2. **Join Gate, Lobby & Team Assignment (`/room/{code}`):**
   - Prominent room-code ticket pill with `Copy Invite Link` confirmation, avatar-initial player chips, Host/Driver/Offline status tags, and balanced Team A vs. Team B cards with clear Host progression buttons.
3. **Secret Page Pick & Countdown:**
   - WAI-ARIA 1.2 compliant combobox autocomplete (`type="text"`, `role="combobox"`, `aria-autocomplete="list"`, `aria-expanded`, `aria-controls`, `aria-activedescendant`, and deterministic `<li role="option" id="...">` items) applied consistently across all three picker inputs (`#pick-search-input`, `#solo-start-input`, `#solo-target-input`). Using `type="text"` prevents browser-native `type="search"` `Escape` clearing, and every close path (`< 2` chars, 0 results, `blur`, `Enter`, `Escape`, fetch error, and phase transition) resets `aria-expanded="false"` and clears `aria-activedescendant`.
   - `Random Article` button with loading state, team lock-in pills (`Picking…` vs `Locked ✓`), and mode-aware Countdown card (`"Coin Flip Result"` in 2-Team mode vs `"Solo Time-Trial Route"` in Solo mode) showing `Start → Target` and tabular `3, 2, 1, GO!`.
4. **Focused Race Workspace (`RACING`, `WINNER_DECLARED`, `FINISHED_CONTINUE`):**
   - **Viewport Budget & Responsive Shell:** `.race-shell` uses flex layout (`min-height: 0; flex: 1`) inside a `100dvh` room viewport (no hardcoded `min-height: 620px` overflow trap). On narrow mobile viewports (`< 768px`), `#minimap-panel` defaults to collapsed (expandable via `Trace` HUD toggle) so `#own-scroll` retains comfortable vertical reading height.
   - **Compact Top HUD (`<header class="race-hud">`):**
     - Responsive flex/grid bar with `min-width: 0` and `text-overflow: ellipsis` on route titles, Solo/Team name badges (`max-width: 140px`), and `#handoff-select` (`max-width: 120px`) so `320px`–`1440px` viewports never overflow horizontally:
       - **Left Cluster:** `← Back` 1-step rollback button (enabled when `isDriver && canNavigate && activeDepth > 0` and no move is in flight), `Links` sidebar toggle button (`aria-expanded`, `aria-controls="link-nav-panel"`), role badge (`Driver` vs `Viewer`), and compact Driver Handoff control (`Pass Driver` select + button when connected teammates exist).
       - **Center Cluster:** High-visibility `Start` → `Target` route pill bar.
       - **Right Cluster:** Team A and Team B scoreboard pills (team color dot, name, live tabular timer, primary `N hops` count, and `M moves · K back` detail; Team B hidden in Solo mode), optional `Time Left` badge, and `Trace` toggle button (`aria-expanded`, `aria-controls="minimap-panel"`).
   - **Winner / Runner-Up Decision Banner:** Docked beneath the HUD during `WINNER_DECLARED` and `FINISHED_CONTINUE` with `Keep Playing to Finish` and `End & View Full Reveal` actions for the runner-up Driver.
   - **Collapsible Live Dual-Trace Strip (`#minimap-panel`):**
     - **Your Team Trace (Left / Full-width in Solo):** Displays your branching path with directional arrows and non-overlapping above/below page titles. Strict ancestor nodes (`status === "ancestor"`) are interactive when `isDriver && canNavigate`: clicking or pressing `Enter`/`Space` dispatches `rollback` to that `node_id` (replacing V1's `.breadcrumb-bar`).
       - **DOM Stability & Deferred Auto-Scroll:** Each trace container caches a render signature including `node_id`, `parent_id`, `depth`, `status`, `display_title`, and `canRollback` (cleared on `raceView.reset()`) so opponent `room_state` updates do **not** wipe and recreate Your Team Trace DOM. Horizontal auto-scroll to the active node runs when `current_node_id` changes (if `#minimap-panel` is visible) and re-runs whenever `#minimap-panel` is toggled from hidden to visible.
     - **Opponent Trace (Right, 2-Team mode only):** Displays opponent's live branching path with directional arrows, `Start` on depth `0`, hidden step labels (`?`) on `depth >= 1` placed cleanly above/below nodes, dead-end branches visible on rollback, and a live activity status pill in the header:
       - **Precedence & Ordering Rules:** If `oppTeam.finished_at_ms != null`, the pill permanently displays `Finished ✓` and ignores any trailing `drama_alert` pulses (including the opponent's winning `move` alert or a runner-up's `paths_crossed` alert during `FINISHED_CONTINUE`). Otherwise, incoming opponent alerts (`alert.team_id === oppTeamId`, plus `paths_crossed`) pulse the pill using priority ordering (`match_point` > `paths_crossed` > `rollback` > `move`) within an active pulse window so a same-tick `move` alert never clobbers `Paths Crossed` or `Match Point!`. `raceView.reset()` cancels active pulse timers and resets the pill to `Watching`.
   - **Main Gameplay Workspace (`[Left Link Navigator | Full-Width Article Reader]`):**
     - **Left Link Navigator (`<aside id="link-nav-panel">`):**
       - Header shows article-wide `unique_link_count` destinations and `link_sections.length` sections (e.g. `34 destinations · 5 sections`), while each section badge displays the deduplicated link count within that section.
       - **No search/filter text input.**
       - Each section group renders `<div class="link-section-header">` with two sibling buttons (never nested `<button>` elements):
         1. `<button type="button" class="link-section-toggle" aria-expanded="true">` showing section title and section link count badge (collapses/expands the section's link list).
         2. `<button type="button" class="link-section-jump" aria-label="Jump to <Section> in article">` scrolling `#own-scroll` container directly (`ownScrollEl.scrollTo(...)`, never `window`-scrolling `scrollIntoView()`) to `top: 0` for `sec-overview`, `[data-section-id="sec-infobox"]` for `sec-infobox`, or `h2[data-section-id="sec-N"]`.
       - Each link row renders two sibling buttons:
         1. **Primary Link Action (`.link-nav-hop`):** Displays `item.label` plus a secondary `→ item.target_title` subtitle whenever whitespace/underscore-collapsed lowercase `label` differs from `target_title`. Reads live controller permissions dynamically at click time: if `canHop()` is true, triggers `navigate`; otherwise scrolls to and highlights the link in `#own-scroll`.
         2. **Locate-in-Article Action (`.link-nav-locate`):** Icon button (`aria-label="Locate <label> in article"`, `>= 28×28px` hit area) available to both Drivers and Teammate Viewers that scrolls `#own-scroll` via `ownScrollEl.scrollTo(...)` to center `<a class="wiki-link" data-link-id="...">` inside `#own-scroll` and applies `.is-located` highlight pulse for `2.2s`.
       - **Responsive Drawer Behavior (`< 960px`):** Synchronized via `window.matchMedia("(max-width: 959px)")` across viewport resizes so `#btn-toggle-links[aria-expanded]`, backdrop visibility, and `#own-scroll.inert` stay consistent:
         - On `< 960px`, opening the drawer sets `#own-scroll.inert = true` (preventing `Tab` from leaking into obscured background article links), supports backdrop click and `Escape` close (restoring focus to `#btn-toggle-links`), and **auto-closes immediately upon clicking either Hop or Locate**—moving keyboard focus directly to the located `<a class="wiki-link">` when Locate is activated.
     - **Article Reader (`<article class="wiki-pane own-pane">`):**
       - Spacious warm-paper reading column (`max-width: 82ch`) with an integrated header displaying `<h1 id="own-article-title">`, `unique_link_count` destinations summary, and `View on Wikipedia ↗` source attribution link (replacing V1's `.pane-toolbar`).
       - Responsive Wikipedia tables/media & overflow safety: `.wiki-content` enforces `overflow-wrap: anywhere` on long unbroken tokens, `max-width: 100%; overflow-x: auto` on all `table` and `pre` elements, and unfloats `table.infobox`, `figure`, `.thumb`, `.tmulti`, `.tsingle`, and `.gallerybox` (`float: none; width: 100%; max-width: 100%; margin: 0 0 1rem 0`) below `640px`.
       - **Deadlock-Free In-Flight Navigation Guard:** `sendMessage(payload)` returns `true` only when `ws.readyState === WebSocket.OPEN` and `ws.send(...)` succeeds. `RaceViewController` sets `pendingActionNodeId = expected_node_id` **only** when `sendMessage` returns `true` (sharing the same guard across prose links, Left Link Navigator hops, `← Back`, and Your Team Trace ancestor clicks), and clears `pendingActionNodeId` when `own_article` arrives, when `room_state` revokes active navigation (`!canNavigate`), on `error`, WebSocket `close`, `reset()`, or a `5000ms` safety timeout (not on `room_state` node change, since `room_state` arrives ahead of `own_article`). `canHop()` checks `isDriver && canNavigate` so in-flight Driver double-clicks are ignored rather than falling back to Locate.
       - **Authoritative `activeDepth` Tracking:** `own_article` retains `active_path`, setting `activeDepth = Math.max(0, (msg.active_path?.length || 1) - 1)` atomically alongside `currentNodeId = msg.node_id` (and syncing from `room_state.teams[ownTeamId].active_hops` when `current_node_id` matches).
       - **Teammate Viewer User-Input Scroll Grace Window:** Incoming `teammate_scroll` frames are paused locally for `4000ms` **only** on genuine local user scroll gestures (`wheel`, `touchmove`, `pointerdown`, `keydown` scroll keys on `#own-scroll`) or explicit Locate/Section-Jump clicks—never on programmatic `scrollTop` / `scrollTo` assignments—and reset immediately when a new `own_article` loads.
       - **Phase-Transition Reset Without Input Wipe:** `raceView.reset()` runs whenever `msg.phase` transitions (`msg.phase !== lastPhase`) into `LOBBY`, `TEAM_ASSIGNMENT`, or `PAGE_PICK`, while picker input values (`#pick-search-input`, `#solo-start-input`, `#solo-target-input`) are cleared **only** when entering `LOBBY` or entering `PAGE_PICK` from `REVEAL` or `COUNTDOWN`—never wiping a Driver's in-progress typing when the opposing team locks in during `PAGE_PICK`.
5. **Post-Game Unblurred Reveal (`REVEAL`):**
   - Styled match summary hero card, award cards (`Winner`, `Biggest Rabbit Hole`, `Most Detours`), and side-by-side unblurred trace trees using the new non-overlapping above/below label + directional arrowhead layout, plus chronological timestamped node lists linking to English Wikipedia.

### 3.3 Trace Graph Geometry, Accessibility & Non-Overlap Guarantee (`trace.js`)
- **Explicit Dimensions & Strict Column-Parity Band Rule:**
  - **Band Assignment:** Every node label uses `text-anchor="middle"` centered at `cx` and strict column parity: **even columns (`col % 2 === 0`) always use the above-band** (`y = cy - r - 9`), and **odd columns (`col % 2 === 1`) always use the below-band** (`y = cy + r + 17`). Because every row in a given column shares the same band, row `k` below-band and row `k + 1` above-band **never co-occur in the same column**.
  - **Compact Labeled (`showLabels: true, compact: true`):** `colStep = 148`, `rowStep = 60`, `r = 7`, `padX = 76`, `padTop = 34`, `padBottom = 34`, max character pre-truncation `14` chars + pixel width clamp `maxLabelPx = 104` (`maxHalfWidth <= 52px`).
  - **Reveal Labeled (`showLabels: true, compact: false`):** `colStep = 172`, `rowStep = 68`, `r = 8`, `padX = 88`, `padTop = 38`, `padBottom = 38`, max character pre-truncation `18` chars + pixel width clamp `maxLabelPx = 124` (`maxHalfWidth <= 62px`).
  - **Opponent Hidden-Title (`showLabels: false, compact: true`):** `colStep = 58`, `rowStep = 52`, `r = 6`, `padX = 36`, `padTop = 30`, `padBottom = 30`, `maxLabelPx = 36` (`"Start"` on `col = 0`, `"?"` on `col >= 1`).
  - **Proportional-Font Pixel Width Clamp (Visibility-Aware):** When `<svg>` is rendered in a visible container (`svg.getBoundingClientRect().width > 0`), any `<text>` element with `textEl.getComputedTextLength() > maxLabelPx` receives `textLength="${maxLabelPx}"` and `lengthAdjust="spacingAndGlyphs"`. If rendered while `#minimap-panel` is `[hidden]` (`getComputedTextLength() === 0`), clamping is deferred and executed immediately upon panel expansion (`clampAndScrollTrace`), and view activation (`showView`) always un-hides `#view-race` / `#view-reveal` before rendering traces.
- **Orthogonal-Rounded Edge Geometry:**
  - Same-row edges (`y1 === y2`) run horizontally along `y = y1` from `x1 + r + 2` to `x2 - r - 7`, ending in an explicit SVG `<polygon>` directional arrowhead tip (`6px` long, colored identically to the edge stroke).
  - Branched edges (`y2 > y1`) route horizontally from `(x1 + r + 2, y1)` to the **column midpoint gutter** `gutterX = x1 + colStep / 2` (with `8px` quadratic corner radius), drop vertically along `x = gutterX` from `y1` to `y2`, and run horizontally from `gutterX` to `(x2 - r - 7, y2)` into the `<polygon>` arrowhead tip.
  - **2D Non-Overlap Proof:**
    - Horizontal strokes exist exclusively on `y = rowY` (`±1.5px`). Above-band glyphs occupy `[cy - r - 21, cy - r - 7]` and below-band glyphs occupy `[cy + r + 5, cy + r + 19]`, keeping `>= 5.5px` vertical clearance from `rowY` and `>= 18px` vertical clearance between same-column rows across all three modes (`rowStep >= 52`).
    - Vertical drop strokes exist exclusively at `gutterX = x1 + colStep / 2` (`x1 + 74` compact, `x1 + 86` Reveal, `x1 + 29` Opponent). Clamped centered labels on column `col` end at `<= x1 + maxHalfWidth` (`>= 11px` left of `gutterX`), and clamped centered labels on column `col + 1` across all rows begin at `>= x2 - maxHalfWidth` (`>= 11px` right of `gutterX`), guaranteeing zero text-to-edge and zero text-to-text intersection.
- **Edge Paint Order:** `dead_end` edges are appended to the SVG **before** active/ancestor/target edges so solid active path trunks always paint cleanly over shared branch exits.
- **ARIA, Focus Ring Separation & WCAG 2.2 AA SC 2.5.8 Target Size:**
  - Interactive SVGs (`onRollbackToNode` active) use `role="group"` (never `role="img"`); static SVGs (Opponent Trace, Reveal) keep `role="img"`.
  - Each interactive strict-ancestor node renders `<g role="button" tabindex="0" class="trace-node-btn" aria-label="Roll back to <Full Title>">` with CSS `outline: none` on `<g>`, containing:
    1. A transparent `<rect width="32" height="32">` hit target centered on `(cx, cy)` (`32×32px >= 24×24px` WCAG 2.5.8 AA minimum); and
    2. A dedicated `<circle class="trace-focus-ring" r="${r + 3.5}">` around the node circle (`r = 10.5px`, staying strictly inside the `r + 7` / `r + 5` label clearance band so hover/focus rings never touch `<text>` glyphs).

### 3.4 Backend & WebSocket Contract Changes (`api-and-interface-design`)
- **Complete Opponent-HTML Dead-Code Removal (`models.py`, `wiki_sanitizer.py`, `room_manager.py`, `ws_manager.py`, `main.py`):**
  - Remove `opponent_html` from `ArticleData` and enforce `model_config = ConfigDict(extra="forbid")` on `ArticleData`, `ArticleLinkItem`, and `ArticleLinkSection`.
  - Delete `_build_opponent_html`, `_redacted_bars`, `_build_title_pattern`, `_redact_title_mentions_in_tag`, `_is_heading_boundary_in_lead`, `_redact_lead_bold`, `_replace_media_box`, `_PAREN_DISAMBIG_RE`, unused `NavigableString` import, `mw-selflink` span preservation, `mw-selflink` & `redacted-*` entries in `ALLOWED_CLASSES`, and `data-link-id`/`aria-hidden` on `SAFE_ATTRS["span"]` in `wiki_sanitizer.py`.
  - Remove `NavigationResult.clicked_link_id` (`room_manager.py`), remove `clicked_link_id` parameter from `ws_manager.broadcast_team_article` (and its call site in `main.py`), delete `_opponent_article_payload`, and stop emitting `opponent_article`, `opponent_click_flash`, and `opponent_scroll`. (Keep `TraceNode.clicked_link_id` and `TraceEvent.clicked_link_id` audit fields intact.)
- **Hardened Sanitizer & Section-Grouped Link Extraction (`models.py`, `wiki_sanitizer.py`):**
  - `ArticleLinkItem`: `{ link_id: str, label: str, target_title: str }`
  - `ArticleLinkSection`: `{ section_id: str, title: str, links: list[ArticleLinkItem] }`
  - **Chrome & `<section>`-Wrapped Excluded Section Stripping:**
    - Add `".sidebar"` to `CHROME_SELECTORS` so MediaWiki template sidebars (and their internal `<h2>` headings) are decomposed alongside `.navbox` and `.side-box`.
    - Upgrade `_strip_excluded_sections(root)` to inspect `<section>` wrappers by checking **only** each `<section>`'s leading direct heading child (`<h2>` or `div.mw-heading2`) against `EXCLUDED_SECTION_IDS` (never scanning deeper `<h3>`/`<span>` descendants that could false-positive on a valid section) and decomposing excluded `<section>` subtrees so `<section>`-wrapped references never leak into `own_html` or `link_sections`.
  - **Self-Link & Empty/Format-Only Anchor Filtering:**
    - Define `_extract_clean_text(tag: Tag) -> str` converting `<br>` descendants to spaces while concatenating inline text nodes directly (preserving `H<sub>2</sub>O` as `"H2O"` and `<i>1990</i>s` as `"1990s"`), stripping Unicode format/zero-width characters (`[\u200b-\u200f\ufeff\u00ad]`), and collapsing whitespace (`\s+`, including `\u00a0`) to single ASCII spaces.
    - Reject anchors with classes `{"new", "external", "extiw", "mw-selflink", "selflink"}`, anchors whose target normalizes equal to `normalize_wiki_title(canonical_title)` (preventing playable self-loop moves), and anchors whose `_extract_clean_text(anchor)` is empty—unwrapping them cleanly without assigning a `link_id`.
  - **Post-Allowlist Section Stamping & Grouping** (executed **after** `_enforce_tag_and_attr_allowlist(root)` and **before** `own_html = root.decode_contents()`):
    - Walk elements in document order, tracking whether the first qualifying body `<h2>` (an `<h2>` not nested inside `<table>` or `<blockquote>`, whose `_extract_clean_text(h2)` is non-empty) has been seen:
      - Each qualifying body `<h2>` (whether bare, inside `<div class="mw-heading mw-heading2">`, or inside `<section>`, counted once on the `<h2>` element itself) receives `data-section-id="sec-N"` (`N = 1, 2, ...`) and starts a section titled with `_extract_clean_text(h2)`. Empty `<h2>` tags are ignored.
      - Before the first qualifying body `<h2>`, links inside a `table.infobox` group into `"Quick Facts"` (`section_id="sec-infobox"`), stamping `data-section-id="sec-infobox"` on the **first lead `table.infobox` that contains at least one eligible `a.wiki-link`**. All other pre-`<h2>` links group into `"Overview"` (`section_id="sec-overview"`). Any `table.infobox` after the first body `<h2>` belongs to its enclosing `<h2>` section.
      - Section order: `"Overview"` (if non-empty), `"Quick Facts"` (if non-empty), then each body `<h2>` section (if non-empty).
      - Within each section, links are deduplicated by `normalize_wiki_title(target_title)`, keeping the first `link_id` in that section with its cleaned `label` and `target_title`.
- **JSON-Safe WebSocket Protocol Updates (`ws_manager.py`):**
  - `_own_article_payload` serializes `link_sections` using `[s.model_dump(mode="json") for s in article.link_sections]` (ensuring stdlib `json.dumps` inside `websocket.send_json` never receives raw Pydantic instances), and includes `outgoing_link_count: article.outgoing_link_count` (`len(link_map)`), `unique_link_count: len(article.normalized_targets)`, and `active_path`.
  - `relay_scroll` relays `teammate_scroll` strictly to connected peers on `sender.team_id`; opposing team peers receive zero scroll frames.
  - `project_room_state` continues redacting opponent `picked_display_title` and opponent trace node `canonical_title`, `display_title`, and `source_url` (`None`) until `RoomPhase.REVEAL`.

---

## 4. Tech Stack, Commands, Project Structure & Code Style

### Tech Stack
- **Backend:** Python 3.12+, FastAPI, Starlette WebSockets, Pydantic v2, `httpx`, `beautifulsoup4` + `lxml`, `jinja2`
- **Frontend:** Vanilla HTML5, Modern CSS3 (custom properties, CSS Grid/Flexbox, `prefers-reduced-motion`), Vanilla ES Modules
- **Testing & Quality:** `pytest`, `pytest-asyncio`, Starlette `TestClient`, `ruff` (lint + format), `playwright-cli` / Chrome DevTools browser verification

### Commands
```bash
# Run full unit, integration & security test suite
.venv/bin/pytest -q

# Run focused test module
.venv/bin/pytest tests/test_wiki_sanitizer.py -q

# Lint & format check
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests

# Auto-format
.venv/bin/ruff format src tests

# Start local dev server
.venv/bin/uvicorn wiki_chase.main:app --host 127.0.0.1 --port 8000
```

### Project Structure
```text
README.md                                 # Updated architecture & gameplay overview (no split-screen prose)
docs/
├── intent/v2-focused-ui-ux.md            # Confirmed interview-me intent
└── spec/
    ├── README.md                         # Iteration index
    ├── 001-v1-core-game/                 # Shipped V1 spec (immutable)
    └── 002-v2-focused-ui-ux/             # V2 delta spec, plan, and tasks
        ├── SPEC.md
        ├── plan.md
        └── tasks.md
src/wiki_chase/
├── models.py                             # Domain & payload models (+ ArticleLinkSection/Item, - opponent_html)
├── wiki_sanitizer.py                     # Allowlist HTML sanitizer + section link extractor (- opponent redactor)
├── room_manager.py                       # Authoritative game engine (- unused NavigationResult.clicked_link_id)
├── ws_manager.py                         # Recipient-scoped state & own_article projection (- opponent_* messages)
├── main.py                               # FastAPI routes, WS dispatcher, CSP & security headers
├── templates/
│   ├── index.html                        # Redesigned Landing page
│   └── room.html                         # Redesigned Room stages & focused Race workspace
└── static/
    ├── css/styles.css                    # Elevated Editorial-Game design system (CSP-safe, AA contrast)
    └── js/
        ├── app.js                        # Room controller, HUD, combobox ARIA, interactive dual-trace wiring
        ├── link_nav.js                   # Section-grouped Left Link Navigator component + mobile drawer
        ├── race.js                       # Focused own-article reader, locate-and-highlight, in-flight lock, scroll sync
        ├── trace.js                      # Midpoint-gutter SVG trace renderer with above/below labels & click rollback
        ├── landing.js                    # Landing page room creation/join flow
        └── session.js                    # Per-tab sessionStorage token helper
tests/
├── fakes.py                              # Backward-compatible FakeWikiClient (+ optional rich multi-section HTML)
├── test_models.py
├── test_wiki_sanitizer.py
├── test_wiki_client.py
├── test_awards.py
├── test_room_manager.py
├── test_api_and_ws.py
├── test_security.py
└── test_review_regressions.py
```

### Code Style
- Python: strict type annotations (`from __future__ import annotations`), Pydantic v2 models, small single-purpose functions, `ruff` line length `100`.
- Frontend JS: focused ES modules, DOM construction via `createElement` + `textContent` (never `innerHTML` for titles/labels/nicknames; `innerHTML` used solely for server-allowlisted `msg.html`), dynamic permission lookup on actions (never capturing stale `canHop` booleans in closures), zero inline `style` attributes.

```javascript
function normalizeCompareText(value) {
  return String(value || "").replace(/[\s_]+/g, " ").trim().toLowerCase();
}

// Good: Dynamic permission check + whitespace-normalized target_title subtitle + sibling locate button
function createLinkRow(item, { canHop, onHop, onLocate }) {
  const row = document.createElement("div");
  row.className = "link-nav-item";

  const hopBtn = document.createElement("button");
  hopBtn.type = "button";
  hopBtn.className = "link-nav-hop";

  const labelSpan = document.createElement("span");
  labelSpan.className = "link-nav-label";
  labelSpan.textContent = item.label;
  hopBtn.appendChild(labelSpan);

  if (item.target_title && normalizeCompareText(item.label) !== normalizeCompareText(item.target_title)) {
    const targetSpan = document.createElement("span");
    targetSpan.className = "link-nav-target";
    targetSpan.textContent = `→ ${item.target_title}`;
    hopBtn.appendChild(targetSpan);
  }

  hopBtn.addEventListener("click", () => {
    if (canHop()) {
      onHop(item.link_id);
    } else {
      onLocate(item.link_id);
    }
  });

  const locateBtn = document.createElement("button");
  locateBtn.type = "button";
  locateBtn.className = "link-nav-locate";
  locateBtn.setAttribute("aria-label", `Locate ${item.label} in article`);
  locateBtn.title = "Scroll to and highlight in article";
  locateBtn.textContent = "⌖";
  locateBtn.addEventListener("click", () => onLocate(item.link_id));

  row.append(hopBtn, locateBtn);
  return row;
}
```

### Testing Strategy
- **Unit Tests (`tests/test_wiki_sanitizer.py`, `tests/test_models.py`):** Retain all existing own-HTML security assertions (`<math>`, `<dialog>`, `WP:`, `Wikipedia_talk:`, colon-bearing `ns=0` links, parser comments, external image stripping) while adding tests for self-link/format-char/empty-anchor unwrapping, `<section>`-wrapped excluded section removal, `.sidebar` decomposition, section-grouped link extraction (`Overview`, lead `Quick Facts` vs mid-article infoboxes, `<div class="mw-heading2"><h2>` and `<section>` handling, per-section deduplication, `data-section-id` stamping), and `ArticleData` `extra="forbid"` without `opponent_html`. Keep `FakeWikiClient` default `L1..Ln` link numbering backward-compatible while adding optional multi-section/infobox fixture pages.
- **Integration, Regression & Security Tests (`tests/test_api_and_ws.py`, `tests/test_security.py`, `tests/test_review_regressions.py`):** Verify JSON-serialized `own_article` delivers `link_sections` and `unique_link_count`, zero `opponent_article`/`opponent_scroll`/`opponent_click_flash` frames cross the wire, a **3-player match** verifies `teammate_scroll` syncs same-team Teammate Viewers while opponents receive zero scroll frames, zero opponent title leakage prior to `REVEAL`, forged `link_id` rejection, and CSP headers.
- **Live Browser E2E & Visual Verification (`playwright-cli` & Chrome DevTools):** Run a real local server across two independent browser tabs/sessions + responsive viewports (`320px`, `768px`, `1024px`, `1440px`), asserting zero console/CSP errors, zero horizontal overflow, zero SVG text-to-edge/text-to-text/ring-to-text bounding-box overlaps (including wide uppercase titles and multi-branch odd/even column dead ends), working sidebar hop + container-scoped locate-and-highlight scroll (including mobile drawer auto-close + focus handoff and mid-article Driver handoff), interactive trace ancestor rollback, drama alerts + Opponent Trace `Finished ✓` / priority pill, and Reveal awards/trees.

---

## 5. Boundaries

- **Always do:**
  - Follow TDD (write/update failing tests before changing backend/contract behavior).
  - Run `.venv/bin/pytest -q`, `.venv/bin/ruff check src tests`, and `.venv/bin/ruff format --check src tests` after every code slice.
  - Keep `docs/spec/001-v1-core-game/` untouched and immutable.
  - Maintain strict `Content-Security-Policy` (`script-src 'self'`, `style-src 'self'`, `img-src 'self' https://upload.wikimedia.org`), server-side HTML allowlisting, `sessionStorage`-only tab tokens, and Wikipedia CC BY-SA 4.0 attribution.
  - Verify WCAG 2.2 AA contrast (`>= 4.5:1` text, `>= 3:1` UI/graphical components), `>= 24×24px` target sizes (SC 2.5.8), keyboard operability, and non-color state indicators across all interactive elements.
- **Out-of-bounds without spec revision:**
  - Adding any third-party Python or npm runtime dependencies.
  - Changing core game state-machine transitions (`LOBBY → TEAM_ASSIGNMENT → PAGE_PICK → COUNTDOWN → RACING → WINNER_DECLARED → FINISHED_CONTINUE → REVEAL → ENDED`) or V1 award definitions.
- **Never do:**
  - Display an opponent page/prose view or transmit opponent article HTML/titles over WebSocket before `REVEAL`.
  - Add a text search/filter box to the Left Link Navigator.
  - Use `localStorage`, inline `style="..."` attributes, or `data:` CSS background images.
  - Weaken HTML sanitizer allowlists, CSP headers, or existing test coverage.

---

## 6. Success Criteria

1. **No Split-Screen / No Opponent Prose:** `#opp-pane` is absent from the DOM; `ArticleData` forbids `opponent_html`; WebSocket traffic during `RACING` emits zero `opponent_article`, `opponent_scroll`, or `opponent_click_flash` frames; opponent progress is visible strictly through the Opponent Trace (`Start` + `?` hidden-title nodes with dead-end branches and priority-ordered `Finished ✓` / alert status pill) and non-blocking drama alerts (`Move`, `Rollback`, `Paths Crossed`, `Match Point`).
2. **Zero Trace Label/Arrow Overlap & Interactive Rollback:** Every edge in `renderTraceSvg` (both live trace and post-game Reveal) includes a directional `<polygon>` arrowhead (`▶`) and routes via midpoint gutters with strict column-parity above/below bands and pixel-width clamping (`textLength`) so zero `<text>` bounding boxes intersect any edge, arrowhead, focus ring, or other `<text>` across even/odd columns and multi-branch subtrees (verified programmatically in live browser DOM); Drivers can click or press `Enter`/`Space` on any strict ancestor node (`32×32px` hit target inside `role="group"`) in Your Team Trace (or click `← Back`) to roll back directly, without opponent updates wiping focus or scroll state.
3. **Decluttered Chrome with 100% Feature Parity:** Separate `.breadcrumb-bar` and `.pane-toolbar` bars are removed; the Race screen uses a single compact responsive HUD + collapsible Dual-Trace strip above `[Left Link Navigator | Article Reader]` while preserving `Start → Target` route, per-team timers, hops/moves/rollbacks, time-cap countdown, Driver role & dynamic handoff, drama alerts, runner-up Continue/Reveal controls, Teammate Viewer scroll sync (with user-input scroll grace pause), and Wikipedia CC BY-SA 4.0 attribution.
4. **Section-Grouped Left Link Navigator (Hop + Locate):** Every `own_article` payload provides JSON-safe `link_sections` (`Overview`, lead `Quick Facts` when infobox links exist, and body `<h2>` sections, deduplicated per section, self-links/format-only/empty anchors and `<section>`-wrapped excluded sections stripped, with no text-search input). In the UI, Drivers can click any sidebar link to hop immediately (with deadlock-free in-flight double-click protection and live permission updates on handoff) AND click its inline Locate button to scroll `#own-scroll` and highlight that link in prose (auto-closing the drawer and moving focus to the link on `< 960px`; Teammate Viewers can also locate/highlight links locally).
5. **Cohesive Visual Polish & Accessibility:** Landing, Join Gate, Lobby/Team Assignment, Secret Page Pick, Countdown, Race, Reveal, and Ended screens share the Elevated Editorial-Game visual system, render cleanly at `320px`, `768px`, `1024px`, and `1440px` with zero horizontal overflow or console/CSP errors, and pass WCAG 2.2 AA contrast (including dead-end trace strokes/text), SC 2.5.8 target size, and WAI-ARIA 1.2 `type="text"` combobox/keyboard navigation checks.

---

## 7. Out of Scope (Deferred)

- **Keyword Search / Filter in Link Navigator:** Intentionally excluded so players navigate structurally by section and context rather than typing target substrings.
- **Full Dark-Mode Article Prose:** Deferred; V2 pairs a dark-ink game frame with a light editorial reading canvas for reading comfort.
- **Host Disconnect Grace Period / Identical Pick Conflict Handling / Mid-Race Forfeit:** Tracked separately in [docs/BACKLOG.md](../../BACKLOG.md) and out of scope for this UI/UX redesign.
- **Interactive Post-Game Timeline Scrubber Replay:** Deferred to a future iteration (Reveal uses static unblurred trace trees + chronological node list).

---

## 8. Open Questions

None — all requirements were clarified and confirmed during the `interview-me` phase ([docs/intent/v2-focused-ui-ux.md](../../intent/v2-focused-ui-ux.md)).
