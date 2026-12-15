# Spec Delta: Intuitive Race UX, Scout-First Navigation, Rival Telemetry & Wikipedia Previews (V4)

**Iteration:** `006-intuitive-race-ux`  
**Status:** implemented  
**Base Specs:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md), [002-v2-focused-ui-ux/SPEC.md](../002-v2-focused-ui-ux/SPEC.md), [005-group-play-polish/SPEC.md](../005-group-play-polish/SPEC.md)  
**Confirmed Intent:** [docs/intent/intuitive-race-ux.md](../../intent/intuitive-race-ux.md)

---

## 0. Capability Map

| Module ID | Responsibility | Depends On |
| :--- | :--- | :--- |
| `wiki-previews` | MediaWiki lead thumbnail + 1-line summary lookup, caching, `GET /api/wiki/preview`, enriched `GET /api/wiki/random`, and access-gate guest allowlisting | — |
| `race-telemetry-and-memory` | Authoritative `last_move_at_ms` / `avg_move_ms` team pace metrics, per-anchor section/label indexing, and per-team redirect-aware `link_states` (`visited` / `dead_end`) on `own_article` | — |
| `teammate-link-ping` | Benign-race-safe `suggest_link` WebSocket command, team-only `teammate_link_ping` broadcast with authoritative `suggestions` list, and opt-in `Follow Driver` scroll mode | `race-telemetry-and-memory` |
| `decluttered-shell-and-hud` | Landing/Room instructional clutter removal, full-width Own Trace with WCAG 1.4.13 floating node popover, Rival Telemetry HUD capsule, focus-safe Driver handoff menu, cross-browser hop `<progress>`, and SVG iconography | `wiki-previews`, `race-telemetry-and-memory` |
| `scout-first-link-nav` | Locate-on-label-click + dedicated `Hop` / `Suggest` row controls, visited/dead-end/suggested badges in prose, `Page Links` rows & section headers, and `220px`-safe single-bar sidebar header | `race-telemetry-and-memory`, `teammate-link-ping`, `decluttered-shell-and-hud` |

**Build order:** `wiki-previews` → `race-telemetry-and-memory` → `teammate-link-ping` → `decluttered-shell-and-hud` → `scout-first-link-nav`

---

## 1. Objective

Transform Wiki Chase's UI/UX from a chrome-heavy V2/V3 screen into a calm, self-explanatory, tactically sharper game for multiplayer teams and solo racers:

1. **Aggressive De-Cluttering (Landing → Race):** Strip tutorial strips, tip boxes, helper banners, permanent trace inspector footers, and always-open HUD `<select>` controls; replace raw ASCII glyphs (`«`, `»`, `§`, `⌖`, `←`) with crisp inline SVGs; and add a zero-layout-shift `<progress>` indicator during hops.
2. **Full-Width Own Trace + Compact Rival Telemetry:** Remove the mid-race Opponent SVG trace box from `#view-race` completely (saving side-by-side branching graphs strictly for the post-game `REVEAL` stage), give Your Team's trace 100% horizontal width with an on-demand floating hover/focus node inspector, and distill the opponent into a compact **Rival Telemetry** HUD capsule (`Hops · Moves · Back · Avg s/move · Live status`, plus revealed current article when a finished team is spectating `FINISHED_CONTINUE`).
3. **Scout-First `Page Links` & Visited/Dead-End Link Memory:** Make clicking a link's **name** in `Page Links` always scroll to and highlight the link inside the article, add a dedicated **`Hop`** button on the right for deliberate Driver hops, and visually mark **already-visited** (active path) and **rolled-back (dead-end)** links in both the article body and `Page Links` (including section-header counters).
4. **Active Teammate Viewer Dynamic:** Stop forced 150ms Driver scroll-hijacking on Viewers by default (replacing it with an opt-in `Follow Driver` toggle that immediately applies the latest cached Driver scroll ratio), and let Viewers **ping/suggest links** (from `Page Links` or article prose) to highlight candidates in their Driver's `Page Links` and article without forcing a move.
5. **Authentic Wikipedia Visual Previews:** Show real **Wikipedia lead thumbnails + 1-line descriptions** where topic context improves gameplay—on `Page Pick` (before/after locking in searched or random articles), on the `Countdown` route reveal cards, and inside an on-demand hover/click popover on the HUD `Start` and `◎ Target` pills (zero permanent race-screen height).

---

## 2. Current Behavior (V3 Baseline)

- **Top-of-screen chrome (`room.html`, `styles.css`):** `#view-race` stacks `.race-hud` (with an always-visible `<select id="handoff-select">` + `Pass Driver` button) above a 2-column `#minimap-grid` (`#minimap-own-box` + `#minimap-opp-box`), where each card renders a permanent `.trace-inspector` footer bar (`"Hover or focus a node for full article name and timing"`), consuming ~30–35% of laptop height before article text.
- **Opponent mid-race display (`room.html`, `app.js`):** `#minimap-opp-box` renders an SVG graph of `"?"` nodes during `RACING` and exposes no average-time-per-move pace metric.
- **`Page Links` interaction & link indexing (`link_nav.js`, `wiki_sanitizer.py`):** Clicking `.link-nav-hop` (the link's label) immediately commits a `navigate` move for the Driver, while locating in the article requires hitting a small `29×30px` `⌖` button. Outgoing links carry no indicator of whether the team already visited or rolled back from that destination, and `ArticleData` discards per-anchor `label` and `section_id` mappings for 2nd+ duplicate occurrences within a section.
- **Viewer experience (`race.js`):** `applyTeammateScroll` forcefully overwrites a Viewer's `ownScrollEl.scrollTop` every 150ms whenever the Driver scrolls (except during a 4s local-scroll grace window), `a.wiki-link` anchors are `tabindex="-1"` / non-interactive for Viewers, and Viewers have no way to ping or suggest a link.
- **Visual context, access gate & copy (`index.html`, `room.html`, `wiki_client.py`, `access_gate.py`):** Articles are picked and chased as bare title strings with no Wikipedia lead thumbnail or 1-line description; `access_gate._WIKI_API_PATHS` only allowlists `/api/wiki/search` and `/api/wiki/random` for room-scoped guest cookies; Landing and Room stages include multi-step tutorial strips, tip boxes, and explanatory helper text.

---

## 3. New Behavior (Specification)

### 3.1 Wikipedia Article Previews (`wiki-previews`)
- **Domain Model (`models.py`):**
  ```python
  class ArticlePreview(BaseModel):
      model_config = ConfigDict(extra="forbid")

      title: str
      display_title: str
      description: str = ""
      thumbnail_url: str | None = None
      thumbnail_width: int | None = None
      thumbnail_height: int | None = None
  ```
- **Error Hierarchy & Upstream Lookup (`wiki_client.py`):**
  - Introduce `class WikiNotFoundError(WikiClientError)` for invalid, missing, or non-main-namespace titles so `GET /api/wiki/preview` returns `404 ARTICLE_NOT_FOUND` on user-input misses while genuine upstream HTTP/timeout `WikiClientError`s still propagate to `main.py`'s `502 WIKI_UPSTREAM_ERROR` handler.
  - Add `async def fetch_preview(self, title: str) -> ArticlePreview` to `WikiClientProtocol`, `MediaWikiClient`, and `FakeWikiClient`.
  - `MediaWikiClient.fetch_preview` validates input first with `_clean_and_validate_title_input(title, WikiNotFoundError)` (supporting pasted Wikipedia URLs and rejecting `|` batch-injection chars), checks a bounded `_TTLCache[ArticlePreview]` (`max_entries=300, ttl_seconds=900`), and queries `https://en.wikipedia.org/w/api.php` (`action=query`, `titles=cleaned`, `redirects=1`, `prop=pageprops|pageimages|description|extracts`, `ppprop=displaytitle`, `piprop=thumbnail`, `pithumbsize=320`, `exintro=1`, `explaintext=1`, `exsentences=1`, `format=json`, `formatversion=2`).
  - Rejects `not pages`, `page.get("missing")`, `page.get("invalid")`, or `page.get("ns", 0) != 0` with `WikiNotFoundError`.
  - **Title & description sanitization:** Strip HTML tags from `pageprops.displaytitle` via BeautifulSoup (defaulting to `canonical_title`); prefer `page.get("description")` else `page.get("extract")`, strip HTML/control chars/excess whitespace, and truncate cleanly to `180` chars (`…`).
  - **Upstream API error & thumbnail validation:** Check `"error" in data or "query" not in data` first (raising `WikiClientError` → `502 WIKI_UPSTREAM_ERROR`) before checking `missing`/`invalid`/`ns != 0` (`WikiNotFoundError` → `404 ARTICLE_NOT_FOUND`). Validate `thumbnail.source` through `_sanitize_img_src(source)` (`https://upload.wikimedia.org/...` only); coerce invalid URLs or non-positive/boolean dimensions (`not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 4000)`) to `None`.
- **Access Gate & HTTP Endpoints (`access_gate.py`, `main.py`):**
  - **`access_gate.py`:** Add `"/api/wiki/preview"` to `_WIKI_API_PATHS` so invited room guests holding `wiki_chase_room_access` are authorized to fetch previews on Staging/Production Cloud Run, while unauthenticated callers still receive `401 ACCESS_REQUIRED`.
  - **`GET /api/wiki/preview?title=<str>`:** Uses its own dedicated `preview_rate_limiter` (`max_requests=120, window_seconds=60.0` per IP); `title: str = Query(min_length=1, max_length=256)` (`422 VALIDATION_ERROR` on empty/oversized queries); catches `WikiNotFoundError` → `404 ARTICLE_NOT_FOUND`, lets upstream `WikiClientError` return `502 WIKI_UPSTREAM_ERROR`, and returns `200` JSON `ArticlePreview` on success.
  - **`GET /api/wiki/random`:** Returns `{"title", "display_title", "preview"}` where `preview` is a best-effort `ArticlePreview` dict (warming `_preview_cache` and falling back to title-only `ArticlePreview` on lookup failure).
  - **Zero extra WebSocket frames or `COUNTDOWN` delay:** Previews are fetched on demand by the client via `GET /api/wiki/preview` (backed by a client-side `Map` cache in `previews.js` + `MediaWikiClient._preview_cache` on the server), keeping `_prepare_countdown` instantaneous, emitting zero extra `room_state` WebSocket frames, and guaranteeing zero `PAGE_PICK` opponent leakage (clients only learn `start_title`/`target_title` once `show_start_target` is `True` in `COUNTDOWN`..`REVEAL`, and only learn `ownTeam.picked_display_title` when `include_titles` is `True`).
- **UI Presentation (`room.html`, `previews.js`, `app.js`, `styles.css`):**
  - **`PAGE_PICK`:** Selecting an autocomplete suggestion, rolling `Random Article`, or receiving own-team `picked_display_title` (when the input is not dirty from a new draft edit) renders `#pick-preview-card` (2-Team) or `#solo-start-preview` / `#solo-target-preview` (Solo) with dimension-reserved `<img>` (with JS `error` listener swapping cleanly via `[hidden]` to an inline SVG encyclopedic monogram fallback), title, and 1-line description. Editing an input clears stale previews immediately, and `PagePickPreviewController.reset()` clears all preview cards on `Play Again` or `revert_countdown_to_pick`.
  - **`COUNTDOWN`:** Upgrade `.countdown-card` container width to `max-width: 680px` (`width: 100%`) and render compact horizontal Start and Target preview cards (`56×56px` thumbnail/monogram + title + 2-line clamped description, rendering title + monogram immediately and slotting cached/fetched preview seamlessly, stacking below `560px`) so `#countdown-number` remains visible above the fold.
  - **Race HUD (`Start` & `◎ Target` Pills):** Interactive buttons (`#btn-hud-start`, `#btn-hud-target`) inside `.hud-route` control `#hud-route-preview` via an explicit dual-trigger state machine:
    - Click / `Enter` / `Space` toggles `pinnedTrigger` (`"start" | "target" | null`), syncing `aria-expanded` on both buttons (`true` only on the active trigger). While pinned, pointer hover/leave never closes or hijacks the card; clicking the other pill switches `pinnedTrigger`; clicking the same pill, clicking outside, or pressing `Escape` closes it.
    - On `(hover: hover)` pointer devices when unpinned, hovering a pill opens `#hud-route-preview` after a `180ms` hover-intent delay and keeps it open across a `150ms` hover bridge when moving the pointer onto `#hud-route-preview` itself (satisfying WCAG 2.2 AA SC 1.4.13 **Hoverable**, **Dismissible** via `Escape`, and **Persistent**), while touch devices (`(hover: none)`) use click-toggle cleanly without synthetic hover conflicts.

### 3.2 Authoritative Rival Telemetry, Anchor Indexing & Per-Team `link_states` (`race-telemetry-and-memory`)
- **Per-Anchor Metadata on `ArticleData` (`models.py`, `wiki_sanitizer.py`):**
  - Extend `ArticleData` with:
    - `link_labels: dict[str, str]` (cleaned visible text for every `link_id` `L1..Ln`)
    - `link_section_ids: dict[str, str]` (exact final section ID `"sec-overview"`, `"sec-infobox"`, or `"sec-1..N"` for every `link_id` `L1..Ln`, assigned after skipping linkless `<h2>` headings)
    - `section_primary_links: dict[str, str]` (maps `f"{section_id}:{target_norm}"` to the deduplicated `ArticleLinkItem.link_id` rendered in `Page Links` for that section)
    - `section_prose_links: dict[str, list[str]]` (maps `f"{section_id}:{target_norm}"` to all prose `link_id`s in that section targeting `target_norm`)
  - Populated in `_extract_link_sections` during `sanitize_wikipedia_html` with zero extra HTML passes.
- **Team Pace Metrics (`models.py`, `room_manager.py`, `ws_manager.py`):**
  - Add `last_move_at_ms: int | None = None` to `TeamState` (updated to `now_ms` on every `navigate` and `rollback`; reset to `None` on `start_race` and `play_again`).
  - Add `@property def avg_move_ms(self) -> int | None` on `TeamState`: returns `None` when `total_moves <= 0` or `last_move_at_ms is None`, otherwise `round(last_move_at_ms / total_moves)`.
  - Expose `"last_move_at_ms": team.last_move_at_ms` and `"avg_move_ms": team.avg_move_ms` on every team in `project_room_state`.
- **Per-Team Redirect-Aware `link_states` on `own_article` (`models.py`, `room_manager.py`, `ws_manager.py`):**
  - Store `resolved_redirects: dict[str, str]` **per `TeamState`** (never shared across teams on `Room`). Extract clean titles via `extract_clean_wiki_title(raw)` (handling pasted Wikipedia URLs) before comparing normalized titles; record public `room.start_alias_norm` when the chosen `start_title` pick came from a redirect alias (never exposing `target_title` pick aliases!), seed each racing team's `resolved_redirects` with `start_alias_norm -> start_norm` on `start_race`, record per-team redirect hops during `navigate`, and clear on `play_again`.
  - In `_own_article_payload(room, team_id, article)`, compute sparse `link_states: dict[str, Literal["visited", "dead_end"]]`:
    1. `active_norms`: normalized `canonical_title` of all nodes in `team.nodes.values()` with `status in {NodeStatus.ACTIVE, NodeStatus.ANCESTOR, NodeStatus.TARGET}`.
    2. `active_direct_ids`: `{n.clicked_link_id for n in team.nodes.values() if n.parent_id == team.current_node_id and n.clicked_link_id and n.status in {NodeStatus.ACTIVE, NodeStatus.ANCESTOR, NodeStatus.TARGET}}`.
    3. `dead_norms`: normalized `canonical_title` of all nodes in `team.nodes.values()` with `status == NodeStatus.DEAD_END` minus `active_norms`.
    4. `dead_direct_ids`: `{n.clicked_link_id for n in team.nodes.values() if n.parent_id == team.current_node_id and n.clicked_link_id and n.status == NodeStatus.DEAD_END}` (subject to `active_norms` override!).
    5. For each `(link_id, target_title)` in `article.link_map.items()`, compute `raw_norm = normalize_wiki_title(target_title)` and `resolved_norm = team.resolved_redirects.get(raw_norm, raw_norm)`:
       - **Strict precedence (`visited` > `dead_end`):** If `link_id in active_direct_ids` or `resolved_norm in active_norms` → `link_states[link_id] = "visited"`.
       - Else if `link_id in dead_direct_ids` or `resolved_norm in dead_norms` → `link_states[link_id] = "dead_end"`.

### 3.3 Active Teammate Viewer Dynamic: Opt-In Scroll & Link Pinging (`teammate-link-ping`)
- **Opt-In `Follow Driver` Scroll Mode (`room.html`, `race.js`, `app.js`):**
  - Viewer scroll sync defaults to **OFF** (`followDriverScroll = false`), persisted per-tab in `sessionStorage` (`wiki_chase_follow_driver`).
  - `RaceViewController` always caches `this._lastDriverScrollRatio` for the active `currentNodeId` (resetting to `null` on `renderOwnArticle` / `reset`), applying it immediately when `followDriverScroll` is `true` OR the instant a Viewer toggles `#btn-follow-driver` from `false` to `true`!
- **Teammate Link Suggestions (`models.py`, `room_manager.py`, `ws_manager.py`, `main.py`):**
  - Define `LinkSuggestion(BaseModel)` (`nav_link_id: str`, `clicked_link_id: str`, `prose_link_ids: list[str]`, `label: str`, `target_title: str`, `section_id: str`, `suggested_by: str`).
  - Store `suggestions: list[LinkSuggestion]` on `TeamState` for `current_node_id`, keyed/deduplicated by `(section_id, target_norm)` / `nav_link_id` (updating `suggested_by` and moving to end if re-suggested), capped at **8** items via **FIFO eviction** of the oldest item, and cleared automatically whenever `team.current_node_id` changes (`navigate`, `rollback`, `start_race`, `play_again`).
  - **Inbound WS frame `suggest_link`:**
    ```json
    {"type": "suggest_link", "expected_node_id": "A_n1", "link_id": "L7"}
    ```
    - Rate-limited via `action_limiter`.
    - Validates sender belongs to a team (`NOT_IN_TEAM`).
    - **Benign race-transition safety:** If `not _can_team_navigate(room, team.team_id)` or `team.current_node_id != expected_node_id` (e.g. Driver hopped or won while the Viewer's click was in flight), `suggest_link` returns `None` as a **benign no-op** (never raising `STALE_NODE` or `INVALID_PHASE` that would flash `#own-pane-error` or trigger a scroll-resetting resync!).
    - Validates `link_id in current_article.link_map` (raising `RoomError("INVALID_LINK", ...)` on forged IDs for the current node).
    - Resolves `target_title = current_article.link_map[link_id]`, `label = current_article.link_labels.get(link_id, target_title)`, `section_id = current_article.link_section_ids.get(link_id, "sec-overview")`, and `nav_link_id = current_article.section_primary_links.get(f"{section_id}:{normalize_wiki_title(target_title)}", link_id)`—so even 2nd+ duplicate prose links map deterministically to their exact section and `Page Links` row without falsely badging other sections!
    - Broadcasts **strictly to connected players on `team.team_id` only** (and includes `"suggestions"` on `_own_article_payload` for reconnects/late joins):
      ```json
      {
        "type": "teammate_link_ping",
        "node_id": "A_n1",
        "ping": {
          "nav_link_id": "L2",
          "clicked_link_id": "L7",
          "label": "Switzerland",
          "target_title": "Switzerland",
          "section_id": "sec-overview",
          "suggested_by": "Bob"
        },
        "suggestions": [...]
      }
      ```
    - Because every `teammate_link_ping` carries the full authoritative `suggestions` list (<=8 items), live clients and reconnecting clients never drift on FIFO eviction. Opposing team sockets NEVER receive `teammate_link_ping` or another team's `suggestions`.

### 3.4 Decluttered Shell, Full-Width Own Trace & Rival Telemetry HUD (`decluttered-shell-and-hud`)
- **Landing & Pre-Race Clutter Removal (`templates/index.html`, `templates/room.html`):**
  - `index.html`: Remove `.game-loop-strip` (`01/02/03`) and `.tip-box`; tighten `.intro-block` to a single crisp headline and concise radio descriptions so `Create a Room` and `Join an Existing Room` sit immediately above the fold.
  - `room.html`: Remove `#team-name-hint`, verbose `#pick-explanation`, and the countdown `"Get ready — only internal blue Wikipedia links count."` paragraph.
- **Streamlined `.race-hud` (`templates/room.html`, `app.js`, `styles.css`):**
  - **Focus-Safe Driver Role & Handoff Popover:**
    - When `isDriver` and connected `teammates.length > 0`: `#btn-driver-menu` (`Driver` + chevron SVG, standard disclosure `aria-expanded` + `aria-controls="driver-handoff-menu"`, no `aria-haspopup`) toggles `#driver-handoff-menu`. `.race-hud` sets `position: relative; z-index: 40` so HUD popovers always layer above `.minimap-panel` (`36`) and `#link-nav-panel` (`33`). Children of `#driver-handoff-menu` are diffed by `player_id:nickname` signature so routine `room_state` broadcasts never destroy focus inside an open menu; losing Driver status or dropping to `0` teammates automatically closes `#driver-handoff-menu` and restores focus safely.
    - When `isDriver` and `teammates.length === 0`: static `#own-role-badge` (`Driver`), `#btn-driver-menu` hidden.
    - When `!isDriver`: static `#own-role-badge` (`Viewer`) + `#btn-follow-driver` toggle (`Follow`, `aria-pressed`).
  - **Compact Rival Telemetry Capsule (`#rival-telemetry`, hidden in `solo` mode):**
    - Replaces `#minimap-opp-box` completely in `#view-race` and carries a complete screen-reader `aria-label` (avoiding ambiguous `"5m"` meter/minute readings).
    - Displays: rival team badge (`#rival-badge`), active hops (`#rival-hops`, `3 hops`), moves & rollbacks (`#rival-moves`, `5 moves · 1 back`, compacting cleanly on `<768px`), unambiguous average pace (`#rival-pace`: `—` when `avg_move_ms == null`, `<1s/move` when `< 1000`, `12s/move` when `Math.round(avg_move_ms / 1000) < 60`, `1m 5s/move` / `1m/move` when `>= 60` rounded seconds), live status pill (`#rival-status` owned exclusively by `RaceViewController`: `Active`, `Moved`, `Rolled back N`, `Crossed!`, `Match Point!`, or sticky `✓ MM:SS` using stored `oppFinishedAtMs`), PLUS `#rival-current-page` (`· On: <Title>`, shown **only** when `ownTeam.finished_at_ms != null` and the server has disclosed the continuing runner-up's active article title during `FINISHED_CONTINUE`).
  - **Cross-Browser Hop Transition Progress Bar (`#hop-progress`):**
    - `<progress id="hop-progress" class="hop-progress" aria-label="Loading Wikipedia article" hidden></progress>` positioned along the top of `.race-workspace` with `position: absolute; top: 0; left: 0; right: 0; height: 3px; z-index: 35; pointer-events: none` (above `#link-nav-panel` `33` and `#link-nav-resizer` `34`, zero layout shift).
    - Cross-browser visible indeterminate animation: style `progress.hop-progress:indeterminate::-webkit-progress-bar` (moving gradient/bar for Blink/WebKit) and `progress.hop-progress:indeterminate::-moz-progress-bar` (in a separate rule for Firefox), and render a steady solid fill bar under `@media (prefers-reduced-motion: reduce)`.
- **Full-Width Single Own Trace (`#minimap-panel`, `trace.js`, `styles.css`):**
  - Remove `#minimap-opp-box`, `#minimap-opp`, and `#inspector-opp` from `room.html` (both teams' branching graphs render side-by-side only on `#view-reveal`).
  - Give `.minimap-panel` `position: relative; z-index: 36` (below `.race-hud` `40`, above `.race-workspace` `33–35`).
  - `#minimap-own-box` spans 100% width (`position: relative`), with a clean header (`[Team Badge] [✓ MM:SS] [N hops · M moves · K back]` left, `[← Back]` SVG button right; `#minimap-own-label` and `#minimap-own-hint` removed).
  - Add `floatingInspector = false` option to `renderTraceSvg`:
    - `#view-reveal` passes `floatingInspector: false` (default), keeping `.reveal-trace-inspector` permanently visible per card.
    - `#view-race` passes `floatingInspector: true`: `defaultInspectInfo` is `null` so `#inspector-own` stays `hidden` on initial render and across hops until a node is hovered or focused; `#inspector-own` overhangs cleanly *below* `#minimap-own-box` (`position: absolute; top: calc(100% - 2px); left: 0.7rem; z-index: 37`) without overlapping SVG nodes, uses a singleton `WeakMap` controller for its `140ms` hover bridge and `Escape` dismiss (zero listener leaks across SVG re-renders), and satisfies WCAG 1.4.13.

### 3.5 Scout-First `Page Links` & Link State Badges (`scout-first-link-nav`)
- **`220px`-Safe Single-Bar Sidebar Header (`room.html`, `link_nav.js`, `styles.css`):**
  - Remove `#link-nav-mode-note`, `.link-nav-toolbar`, and `#own-link-summary`.
  - Single header row inside `#link-nav-panel` fits cleanly even at the `220px` resizer minimum: `[Page Links]` + compact numeric count pill (`#link-nav-summary`, e.g. `"142"` with full descriptive `title`) on the left, and three compact `28×28px` SVG icon buttons on the right (`#btn-expand-all-links`, `#btn-collapse-all-links`, `#btn-collapse-links`, each with explicit `aria-label` and `title`). All sections remain collapsed by default on article load.
- **Scout-First Row Controls (`link_nav.js`):**
  - **Primary button (`.link-nav-locate-btn`, flex: 1):** Clicking the link name (and optional `→ Target` subtitle) closes the `< 960px` mobile drawer first if open (clearing `.wiki-pane.inert` before focusing!) and calls `onLocate(item.link_id, { moveFocus: wasMobileDrawer || event.detail === 0 })` (preserving the 4s `_pauseViewerScrollSync()` grace window when `Follow Driver` is active).
  - **Trailing action controls (dynamically updated on `setPermissions` without needing a new `own_article`):**
    - Active Driver (`isDriver && canNavigate`): **`Hop`** button (`.link-nav-hop-btn` visible, `.link-nav-ping-btn` hidden).
    - Active Teammate Viewer (`!isDriver && canNavigate` in 2-Team mode): **`Suggest`** button (`.link-nav-ping-btn` visible, `.link-nav-hop-btn` hidden).
    - Inactive (`!canNavigate` or Solo non-driver): both trailing buttons hidden.
- **Collision-Free Tactical Badges (Section Headers + `Page Links` Rows + Article Prose):**
  - **Section Headers (`.link-section-meta`):** Alongside the section's total link count, render compact non-color-only counters whenever > 0 in that section: `.sec-badge-suggested` (`★ N`), `.sec-badge-visited` (`↺ N`), and `.sec-badge-dead` (`✕ N`), with descriptive `title` attributes.
  - **`Page Links` Rows:** Render compact `.link-state-pill` chips inside `.link-nav-locate-btn` (`Visited`, `Dead end`, and/or `★ <Nickname>`).
  - **Article Prose (`a.wiki-link`):**
    - Apply `.is-visited` and `.is-dead-end` from `link_states`, and `.is-suggested` from every `prose_link_id` in active `suggestions`.
    - Compose visual styles without clobbering and use CSS empty alt text (`content: " …" / ""`) so screen readers do not double-speak raw Unicode glyph names.
    - **Viewer prose interaction:** While `!isDriver && canNavigate` (2-Team mode), `a.wiki-link` keeps `tabindex="0"` and activates `suggest_link` on `click`, `Enter`, **and `" "` (Space)** (`event.preventDefault()`).
    - Incoming `teammate_link_ping` renders a node-scoped toast in `#drama-toast-stack` (already `aria-live="polite"`, avoiding duplicate `#sr-live-announcer` speech) with a 1-click `Locate` button; `renderOwnArticle` purges prior-node ping toasts (restoring focus safely if a purged `Locate` button was focused) so stale `L1..Ln` IDs never locate on a new page.
    - Unvisited winning Target links on the page are **never** auto-highlighted or spoiled.

---

## 4. Tech Stack, Commands, Project Structure & Code Style

- **Backend:** Python 3.13, FastAPI, Pydantic v2, `httpx`, BeautifulSoup4 + `lxml`.
- **Frontend:** Vanilla ES Modules (`app.js`, `race.js`, `link_nav.js`, `trace.js`, `previews.js`, `celebration.js`, `session.js`, `landing.js`), semantic HTML5, modern CSS (`styles.css`).
- **Commands:**
  - Full tests: `.venv/bin/pytest -q`
  - Focused tests: `.venv/bin/pytest tests/test_room_manager.py -q`
  - Lint: `.venv/bin/ruff check src tests`
  - Format check: `.venv/bin/ruff format --check src tests`
  - Dev server: `.venv/bin/uvicorn wiki_chase.main:app --host 127.0.0.1 --port 8000`
- **Code Style & CSP Invariants:**
  - Zero `.style` property accesses or `setAttribute("style", ...)` in JS; zero `style="..."` attributes in HTML or SVG; zero `data:` URIs in CSS; zero `localStorage` usage (`sessionStorage` only).
  - Every `getElementById("...")` literal in `src/wiki_chase/static/js/*.js` MUST match an `id="..."` in `templates/index.html` or `templates/room.html`, and `previews.js` MUST be included in `test_versioned_assets_are_immutable_and_pages_revalidate`.

---

## 5. Testing Strategy

- **Unit Tests (`tests/test_wiki_client.py`, `tests/test_wiki_sanitizer.py`, `tests/test_room_manager.py`, `tests/test_access_gate.py`):**
  - `MediaWikiClient.fetch_preview`: parses thumbnail + `pageprops.displaytitle` + description, falls back to extract, strips non-`upload.wikimedia.org` thumbnail URLs to `None`, rejects missing/invalid/non-ns0/`|` inputs with `WikiNotFoundError`, propagates upstream HTTP failures as `WikiClientError`, and caches hits.
  - `access_gate`: room-scoped guest cookie authorizes `GET /api/wiki/preview` (`200`/`404`) while unauthenticated requests without Host or room cookie get `401 ACCESS_REQUIRED`.
  - `wiki_sanitizer`: populates `link_labels`, `link_section_ids`, and `section_primary_links` accurately for all prose anchors including 2nd+ duplicates in a section.
  - `TeamState.avg_move_ms`, `last_move_at_ms`, and per-team `resolved_redirects`: zero cross-team redirect leakage, accurate `visited` > `dead_end` precedence (including Start/pick redirects and direct-child rollback edge cases).
  - `RoomManager.suggest_link`: resolves exact `section_id` and `nav_link_id` on duplicate prose anchors, enforces 8-item FIFO eviction, treats stale-node / post-win races as benign `None` no-ops, rejects forged `link_id`s with `INVALID_LINK`, and clears on node transitions.
- **Integration, DOM & Security Tests (`tests/test_api_and_ws.py`, `tests/test_security.py`):**
  - `GET /api/wiki/preview` (`200`, `404 ARTICLE_NOT_FOUND`, `422 VALIDATION_ERROR`, `502 WIKI_UPSTREAM_ERROR`, `429 RATE_LIMITED`) and `GET /api/wiki/random` preview payload.
  - On-demand `GET /api/wiki/preview` hydration and own-team `picked_display_title` privacy in `room_state` (`None` for opponents during `PAGE_PICK`, zero extra WebSocket frames, zero delay on `COUNTDOWN` transition).
  - `suggest_link` over WebSocket: Viewer suggests link → teammates receive `teammate_link_ping` with authoritative `suggestions` list, opposing team receives zero frames, and stale `suggest_link` emits no `error` frame.
  - Updated DOM/ARIA/CSP contract tests: `#minimap-opp-box` absent from `room.html`; `#rival-telemetry`, `#hop-progress`, `#btn-follow-driver`, `#btn-driver-menu`, `#driver-handoff-menu`, `#hud-route-preview`, and `#pick-preview-card` verified; `previews.js` checked in asset mount & `node --check`.
- **Live Browser Verification (`browser-testing-with-devtools` / `playwright-cli`):**
  - Real Chrome multi-tab verification at `1440×900` and `320×568` covering Landing above-the-fold layout, `PAGE_PICK` search/random previews + input-edit clearing, `COUNTDOWN` 680px preview cards, `#view-race` vertical space gain, full-width Own Trace + WCAG 1.4.13 overhanging `#inspector-own` (`Escape` dismiss, hoverable, zero flicker), Rival Telemetry live updates + `FINISHED_CONTINUE` `"On: <Title>"` disclosure, HUD `Start`/`◎ Target` dual-trigger preview hovercard, Driver handoff popover, Scout-first `Page Links` (`220px` resize check, section-header `★`/`↺`/`✕` counters, click-to-locate vs. `Hop`, mobile drawer close-before-locate), Viewer independent scroll + `Follow Driver` immediate catch-up + prose/sidebar `Suggest` ping (`Enter` & `Space`), visible `<progress id="hop-progress">`, and `REVEAL` side-by-side traces with permanent `.reveal-trace-inspector` and **zero console errors**.

---

## 6. Boundaries

- **Always:** Write failing tests first (TDD red-green-refactor); obey strict CSP (zero `.style` in JS, zero `style=` in HTML/SVG, zero `data:` URIs); allowlist `/api/wiki/preview` in `access_gate.py`; keep `resolved_redirects` and `suggestions` strictly per-team; satisfy WCAG 2.2 AA SC 1.4.13 and SC 2.5.8.
- **Ask first:** Adding any external Python or npm dependency; loosening `_CSP_HEADER`; modifying shipped `001`–`005` spec files.
- **Never:** Block `_prepare_countdown` on preview HTTP calls; flash red `#own-pane-error` on benign in-flight `suggest_link` races; leak `start_preview`/`target_preview` during `PAGE_PICK` or `teammate_link_ping` to opponents; render an opponent SVG trace inside `#view-race`; auto-highlight unvisited winning Target links.

---

## 7. Success Criteria

1. Landing and Room stages have zero tutorial strips, tip boxes, or helper filler; `#view-race` displays a compact HUD + full-width Own Trace (with WCAG 1.4.13 overhanging floating node inspector and zero permanent footer) + compact Rival Telemetry (`Hops`, `Moves`, `Back`, `Avg s/move`, `Live status`, plus `On: <Title>` when spectating `FINISHED_CONTINUE`), reclaiming ~80–100px of vertical article height.
2. No opponent SVG trace exists in `#view-race`; both teams' full branching traces and permanent `.reveal-trace-inspector` bars render side-by-side on `REVEAL`.
3. In `Page Links` (clean single-bar header fitting down to `220px`), clicking a link's label closes any mobile drawer and scrolls/highlights in the article without hopping; clicking `Hop` navigates immediately for the Driver with a visible cross-browser `<progress>` bar.
4. Per-team redirect-aware `visited` (`↺`) and `dead_end` (`✕`) states are badged in article prose, `Page Links` rows, and collapsed/expanded `.link-section` headers (`visited` > `dead_end` precedence), without auto-spoiling unvisited Target links.
5. Viewers scroll independently by default (`Follow Driver` opt-in immediately syncs to cached Driver scroll ratio) and can suggest links via `Page Links` or prose (`click`, `Enter`, `Space`), badging the exact section and link for teammates with screen-reader announcement, FIFO-consistent state, benign race handling, and zero cross-team leakage.
6. `Page Pick`, `Countdown`, and HUD `Start` / `◎ Target` dual-trigger popovers display authentic `upload.wikimedia.org` thumbnails (or SVG monogram fallback) + 1-line descriptions without delaying `COUNTDOWN`, starving search rate limits, failing the production passcode access gate for room guests, or leaking picks during `PAGE_PICK`.
7. Full `pytest` suite, `ruff check` / `ruff format`, CSP/DOM contract tests, specialist agent audits, and live multi-tab Chrome verification pass with zero console errors.

---

## 8. Out of Scope (Deferred)

- Tutorial/how-to diagrams, onboarding tours, decorative illustrations, or graphical progress meters.
- Manual 1-click player team swaps in `TEAM_ASSIGNMENT` (deferred to [docs/BACKLOG.md](../../BACKLOG.md) §4).
- Mid-race Forfeit / End & Reveal escape hatch (deferred to [docs/BACKLOG.md](../../BACKLOG.md) §3).
- Auto-highlighting unvisited Target links on Match Point pages.
- Interactive post-game timeline replay scrubber ([docs/BACKLOG.md](../../BACKLOG.md) §5).
