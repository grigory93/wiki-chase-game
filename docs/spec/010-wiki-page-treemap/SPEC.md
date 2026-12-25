# Spec: Wiki Page Treemap View — V1

**Iteration:** `010-wiki-page-treemap`  
**Status:** implemented  
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/20  
**Base Specs:** [006-intuitive-race-ux/SPEC.md](../006-intuitive-race-ux/SPEC.md), [008-ui-clarity-and-target-matches/SPEC.md](../008-ui-clarity-and-target-matches/SPEC.md)  
**Confirmed Intent:** [docs/intent/wiki-page-treemap.md](../../intent/wiki-page-treemap.md)  
**Refined Concept:** [docs/ideas/wiki-page-treemap.md](../../ideas/wiki-page-treemap.md)

---

## Assumptions

The following explicit assumptions underpin this V1 specification — flag any to adjust before approval:

1. **Nested section weight under `Balanced` scale:** Under `Balanced` (`w = term_count^0.65`), each section's outer area equals the sum of its links' transformed weights (so nested leaf areas remain mathematically exact inside their parent container). Under `Exact`, each section's outer area equals the sum of its links' raw `term_count`.
2. **SVG rendering for strict CSP:** Because the server enforces `style-src 'self'` with zero inline `style="..."` attributes (`main.py`), the treemap canvas renders as pure **SVG** (`<svg>`, `<g>`, `<rect>`, `<text>`, `<clipPath>`) positioned via SVG geometric attributes and styled via `styles.css` classes—matching `trace.js`.
3. **Sibling Rail overflow:** On articles with many sections (e.g., 15–25 sections), the Level 2 top Sibling Rail scrolls horizontally with subtle edge fade hints rather than wrapping into multiple rows that steal canvas height.
4. **Desktop-first; mobile not designed in V1:** Wiki Chase does not design for mobile players yet. The Treemap targets pointer + keyboard on desktop. It must not *break* on narrow viewports (it renders, pointer/tap events activate as on desktop, and the existing `Page Links` drawer still closes on locate/jump), but no touch-specific affordances are built. **Extension seam:** tile *inspection* (`inspectTile(linkId)`, driven by hover/focus) and tile *activation* (`activateTile(linkId)`, driven by click/`Enter`/`Space`) are separate internal functions, so a future touch mode (e.g., long-press → inspect, tap → activate) can be added by binding new gestures without restructuring the renderer.
5. **Single-section articles:** When an article has only 1 section (`link_sections.length === 1`), Treemap opens directly into Level 2 for that section (skipping a redundant single-box Level 1 zoom click). When `link_sections.length > 1`, every new article starts at Level 1.

---

## 1. Objective

Add an active, playable **2-layer hierarchical Treemap view** (`Article | Treemap` toggle) to the main `RACING` article pane as a peer alternative to reading Wikipedia prose:

- **Who:** Both **Drivers** and **Viewers**, in Solo Run and 2-Team Race, toggled locally per player (defaulting to `Article`, persisting across hops within the browser tab).
- **What:** A zero-dependency, strict-CSP **squarified treemap** whose top-layer rectangles are the exact sections shown in `Page Links` (`Overview`, `Quick Facts`, body `<h2>` sections) and whose bottom-layer rectangles are the deduplicated outgoing links within each section, weighted by whole-page term occurrence count.
- **Why:** Let racers scan the conceptual landscape of dense Wikipedia pages at a glance and navigate safely via **2-step Spotlight Zoom** (Level 1 full-page overview → click section to expand with clickable **Sibling Rail** → Level 2 click link tile to hop/suggest), with full **`Page Links` parity**, live tactical state badges (`↺ visited`, `✕ dead-end`, `★ suggested`), a **Hover-Intent Concept Peek** inspector reusing `/api/wiki/preview`, and a compact 2-toggle **`Display` popover** (`Sections | Monochrome`, `Balanced | Exact`).

---

## 2. Current Behavior (V4 / Spec 008 Baseline)

- `wiki_sanitizer.py` extracts `link_sections: list[ArticleLinkSection]` where each `ArticleLinkItem` holds `{ link_id, label, target_title }`, deduplicated per section (`Overview`, `Quick Facts`, body `<h2>`), with no whole-page term frequency data.
- `ws_manager.py::_own_article_payload` serializes `link_sections` into the `own_article` WebSocket event alongside `html`, `link_states`, and `suggestions`.
- `.wiki-pane.own-pane` in `room.html` renders only the scrollable sanitized Wikipedia HTML (`#own-scroll` / `#own-article-body`).
- `LinkNavigator` (`link_nav.js`) delegates section jumps (`onJumpSection`) and link locates (`onLocate`) exclusively to prose DOM scrolling in `RaceViewController` (`race.js`).
- `TargetMatchesController` (`target_matches.js`) highlights target-title words in `#own-article-body` and calls `onWillJumpToMatch` before scrolling to a match.

---

## 3. Tech Stack

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, BeautifulSoup4 + lxml (`src/wiki_chase/`).
- **Frontend:** Vanilla ES modules (`src/wiki_chase/static/js/`), Jinja2 HTML (`src/wiki_chase/templates/room.html`), hand-authored CSS (`src/wiki_chase/static/css/styles.css`), strict CSP (`script-src 'self'; style-src 'self'`), zero external JS/CSS libraries.
- **Testing & Quality:** `pytest` + `pytest-asyncio`, `ruff`, `node --check`, and browser/E2E verification.

---

## 4. Commands

```bash
# Run Python unit & integration tests
.venv/bin/pytest

# Lint Python code
.venv/bin/ruff check src tests

# Syntax-check all frontend ES modules
for f in src/wiki_chase/static/js/*.js; do node --check "$f"; done

# Run frontend layout unit tests
node --test tests/js/*.test.mjs

# Run local dev server
.venv/bin/uvicorn wiki_chase.main:app --reload --port 8000
```

---

## 5. Project Structure

```text
src/wiki_chase/
├── models.py                    # Add term_count to ArticleLinkItem
├── wiki_sanitizer.py            # Compute whole-page term_count once during sanitization
├── ws_manager.py                # Serializes ArticleLinkSection (auto-includes term_count)
├── templates/
│   └── room.html                # Article | Treemap toggle, Treemap toolbar, Display popover, SVG stage, inspector bar
└── static/
    ├── css/
    │   └── styles.css           # Treemap layout, hybrid/monochrome palettes, Sibling Rail, inspector, Display popover
    └── js/
        ├── treemap_layout.js    # NEW: Pure, DOM-free squarified layout + weight transforms (importable by Node tests)
        ├── treemap.js           # NEW: 2-step Spotlight SVG renderer, Sibling Rail, keyboard nav, Display popover, Hover-Intent Peek
        ├── race.js              # View mode state, Treemap wiring, Page Links / Toast / Matches cross-view routing
        ├── link_nav.js          # Ensure active-section / locate / keyboard hooks stay seamless with Treemap mode
        └── previews.js          # Reused fetchArticlePreview() + 300-entry LRU cache (no breaking changes)
tests/
├── test_wiki_sanitizer.py       # Term-count unit tests + added-latency guard
├── test_api_and_ws.py           # own_article payload carries term_count
└── js/
    └── treemap_layout.test.mjs  # node --test: squarified layout invariants
```

---

## 6. Detailed Specification (New Behavior)

### 6.1 Server-Side Whole-Page Term Occurrence Counting (`models.py`, `wiki_sanitizer.py`)

1. **Domain Model (`models.py`):**
   - Extend `ArticleLinkItem` with:
     ```python
     class ArticleLinkItem(BaseModel):
         """Single deduplicated outgoing Wikipedia link entry within an article section."""

         model_config = ConfigDict(extra="forbid")

         link_id: str
         label: str
         target_title: str
         term_count: int = Field(default=1, ge=1)
     ```
   - `ws_manager.py::_own_article_payload` already emits `[section.model_dump(mode="json") for section in article.link_sections]`, so `term_count` flows automatically to all clients in `own_article` with full backward compatibility.

2. **Whole-Page Occurrence Algorithm (`wiki_sanitizer.py`):**
   - Runs once inside `sanitize_wikipedia_html` **after** chrome/excluded-section stripping and tag allowlisting, right when `_extract_link_sections` finishes, so counts are cached inside `ArticleData` (zero per-hop recomputation on revisit or fan-out).
   - **Plain-text extraction:** Extract full sanitized text from `root` (`root.get_text(" ", strip=True)`), strip invisible format characters (`_FORMAT_CHARS_RE`), and tokenize into lowercase Unicode word tokens using a single precompiled regex:
     - Strip trailing English possessive clitics (`'s`, `’s`) before word tokenization so `"Sudan's"` counts as a mention of `"Sudan"`.
     - Tokenize with `re.findall(r"[^\W_]+", cleaned_text.lower())` into `tokens: list[str]`.
     - Build two lightweight lookup structures in a single linear pass over `tokens`:
       - `unigram_counts: Counter[str]` (O(1) lookup for 1-word terms).
       - `token_positions: dict[str, list[int]]` (only needed for multi-word terms).
   - **Phrase counting function `_count_term_tokens(term_tokens, tokens, unigram_counts, token_positions)`:**
     - Empty `term_tokens` → `0`.
     - Length 1 → `unigram_counts.get(term_tokens[0], 0)`.
     - Length `k >= 2` → find the rarest token `r` (at offset `r_idx`) in `term_tokens` via `unigram_counts`; if `unigram_counts[r] == 0`, return `0`; otherwise iterate `pos` in `token_positions[r]`, checking `start = pos - r_idx >= 0` and `tokens[start : start + k] == term_tokens`, and count **every matching start position** (overlapping self-matches are counted; this is simpler and indistinguishable from non-overlapping counting for real article titles).
     - *Why token-index instead of mega-regex:* Guaranteed $O(N)$ with zero ReDoS/backtracking risk, handles overlapping terms independently (e.g., `"United States"` and `"United States Army"` both count accurately), and executes in a few milliseconds even on 1.5 MB articles.
   - **Canonical Target Consistency Across Sections (Issue #20 invariant):**
     - Group all extracted `ArticleLinkItem`s across all sections by `target_norm = normalize_wiki_title(item.target_title)`.
     - For each unique `target_norm`, compute **one single authoritative `term_count`**:
       1. Tokenize `canonical_title` (`item.target_title`) and, if it ends with a Wikipedia parenthetical disambiguator like `"Mercury (planet)"`, also tokenize the stripped base title (`"Mercury"`).
       2. Compute `canonical_hits = max(count(canonical_tokens), count(base_canonical_tokens))`.
       3. **Canonical first, label only as fallback:** if `canonical_hits > 0`, set `term_count = canonical_hits` and **ignore displayed labels entirely** (prevents generic piped labels such as `[[Second Sudanese Civil War|war]]` from inflating a tile with every "war" on the page).
       4. Only if `canonical_hits == 0`: collect the distinct displayed `label` texts used for this `target_norm` across the article, drop labels that are a single character or consist solely of common stop words, and compute `label_hits = max((count(lbl_tokens) for lbl_tokens in eligible_label_tokens), default=0)`.
       5. Set `term_count = max(1, canonical_hits or label_hits)`.
     - Assign that exact same `term_count` to every `ArticleLinkItem` sharing `target_norm` across every section in `link_sections`.
   - **Invariant:** If `"Sudan"` appears in both `Overview` and `History`, both tiles have the exact same `term_count`, and every tile has `term_count >= 1`.
   - **Note on Issue #20 wording:** The issue describes sizing by how often the term occurs "without being a link". During the confirmed `interview-me` session this was refined to count **all** whole-word mentions (linked + unlinked). Because Wikipedia typically links only the first mention, the two definitions differ by roughly a constant (the number of linked occurrences), and counting all mentions guarantees the `>= 1` floor naturally. This spec is authoritative; Issue #20 should be annotated accordingly.

---

### 6.2 View Toggle & Lifecycle (`room.html`, `race.js`)

1. **Article Pane Header Toggle:**
   - Inside `.article-header` (within `.article-meta`, alongside `View on Wikipedia ↗`), add a compact segmented control (`role="group"` / `aria-label="Page view mode"`):
     - `<button type="button" id="btn-view-article" aria-pressed="true">Article</button>`
     - `<button type="button" id="btn-view-treemap" aria-pressed="false">Treemap</button>`
   - Active only in the `#view-race` workspace (not `PAGE_PICK`, `COUNTDOWN`, or `REVEAL`).
   - **Local per-player preference:** Stored in `sessionStorage` under key `wiki_chase_article_view_mode` (`"article"` | `"treemap"`), defaulting to `"article"` when unset. Persists across hops within the race; independent per player (Driver and Viewer can use different views simultaneously).
   - **Header visibility:** The article title (`#own-article-title`), the `Article | Treemap` toggle, and `View on Wikipedia ↗` remain visible in both modes so the player always sees what page they are on and can flip modes in 1 click.
   - **Container toggling:**
     - In `article` mode: `#own-article-body` is visible (`hidden = false`), `#own-treemap-view` is `hidden = true`, and `#own-scroll` scrolls article prose normally.
     - In `treemap` mode: `#own-article-body` is `hidden = true`, `#own-treemap-view` is visible (`hidden = false`), filling the remaining viewport height of `.wiki-pane` with zero double-scrollbars.
   - **On new article (`renderOwnArticle`):**
     - Pass `msg.link_sections`, `this.currentLinkStates`, and `this.currentSuggestions` to `TreemapController.setArticle(...)`.
     - Reset zoom level: Level 1 if `sections.length > 1`, Level 2 (sole section) if `sections.length === 1`.
     - If currently in `treemap` mode, re-render immediately (pending peeks are cancelled per §6.6.3).
     - Keep `Follow Driver` scroll sync strictly scoped to `article` mode (when a Viewer is in `treemap` mode, incoming Driver scroll ratios are cached as `_lastDriverScrollRatio` and only applied if/when they switch back to `article` mode).

---

### 6.3 Squarified Treemap Layout & SVG Renderer (`treemap.js`)

1. **Pure Squarified Algorithm (`computeSquarifiedLayout(items, rect)` in `treemap_layout.js`):**
   - Lives in a separate, DOM-free ES module (`treemap_layout.js`, also exporting `weightFor(termCount, scale)`) so it can be imported both by `treemap.js` in the browser and by `node --test` without a DOM.
   - Implements the standard Bruls–Huizing–van Wijk squarified treemap algorithm in ~60 lines of deterministic pure JS:
     - Sorts positive-weight items descending by `weight` (stable tie-break by original order).
     - Recursively lays out rows along the shorter side of the remaining rectangle `rect = { x, y, width, height }`, minimizing worst aspect ratio $\max(w/h, h/w)$.
     - Guarantees non-overlapping rectangles covering `rect` with `width >= 0` and `height >= 0`.
2. **Scale Transform:**
   - `Balanced` (default): `weight(item) = Math.pow(Math.max(1, item.term_count), 0.65)`.
   - `Exact`: `weight(item) = Math.max(1, item.term_count)`.
   - Section weight = `sum(weight(link) for link in section.links)`.
3. **2-Layer Geometry (Level 1 — Full-Page Overview):**
   - Outer layout: `computeSquarifiedLayout(sections, canvasRect)` with subtle `2px` outer gap between sections.
   - Each section rectangle reserves a crisp header band (when `sectionRect.height >= 26 && sectionRect.width >= 48`, height ~`20px`) displaying truncated section title + link count (`History · 28`), and insets an inner content rectangle (`padding: 2px`) where `computeSquarifiedLayout(section.links, innerRect)` lays out the bottom-layer link tiles.
   - Each link tile renders a `<rect>` plus conditional clipped `<text>` label:
     - Only draw inline `<text>` when the tile is large enough to be legible (e.g., `width >= 44 && height >= 18`), truncating cleanly via SVG `<clipPath>` or measured/estimated character fit + ellipsis so text never bleeds outside a tile.
     - On larger tiles (e.g., `width >= 76 && height >= 34`), show a subtle second line or trailing count (`×14`) and status glyph (`★`, `↺`, `✕`).
     - Tiny tiles still render as crisp clickable/hoverable `<rect>`s and reveal full details immediately in the inspector bar on hover/focus.
4. **Responsive Reflow (`ResizeObserver`):**
   - Observe the treemap SVG stage container with `ResizeObserver` (debounced via `requestAnimationFrame`) so resizing the browser window, toggling the Trace strip, or dragging the `#link-nav-resizer` sidebar smoothly recomputes the exact squarified layout for the new aspect ratio.
   - Guard against zero-dimension hidden containers (re-measure immediately when switching from `article` to `treemap`).
5. **Empty State:** If `link_sections` is empty (e.g., a stub article whose only links are self-links or excluded), `#own-treemap-view` shows a short centered message — `"No links on this page. Use Back to return."` — instead of an empty canvas; the toolbar summary reads `0 links` and the Sibling Rail is hidden.
6. **Keyboard Model (roving tabindex, no Tab flooding):**
   - The SVG stage has `role="group"`, an accessible name (`aria-label="Page treemap: <Article title>"`), and `aria-describedby` pointing to a visually hidden instruction (`"Arrow keys move between items. Enter opens a section or activates a link. Escape returns to all sections."`).
   - **Level 1:** Only section groups participate in navigation; exactly one section has `tabindex="0"` at a time (the rest `-1`), and link tiles are `tabindex="-1"` (pointer-only targets that zoom). Arrow keys move focus between sections in layout reading order (top-to-bottom, then left-to-right by rectangle origin); `Enter`/`Space` zooms in.
   - **Level 2:** Exactly one link tile has `tabindex="0"`; arrow keys move between tiles in layout reading order, `Home`/`End` jump to first/last tile, `Enter`/`Space` activates (hop/suggest), focus also triggers inspection (§6.6).
   - A full page therefore costs **one** Tab stop for the canvas regardless of link count.
7. **Strict CSP Compliance:**
   - Zero `element.style.*` mutations and zero `style="..."` attributes anywhere in `treemap.js` or `room.html`. All geometry uses SVG attributes (`x`, `y`, `width`, `height`, `viewBox`) and all colors/borders/states use CSS classes and custom properties defined in `styles.css`.

---

### 6.4 Two-Step Spotlight Zoom & Sibling Rail

1. **Level 1 (Full-Page Overview):**
   - Toolbar shows a concise status summary (e.g., `12 sections · 184 links`) on the left and the `Display` popover button on the right.
   - Clicking or pressing `Enter`/`Space` on **any section group or any link tile inside a section** zooms into **Level 2** for that section.
   - When the Level 1 click landed on a specific link tile, Level 2 opens with **that same link's tile** selected (roving focus target + inspector populated), so the player does not have to find it again. A click on the section header/frame selects the largest tile.
   - Level 1 **never** sends `navigate` or `suggest_link` (eliminating accidental hops on small tiles).
2. **Level 2 (Spotlight Section View):**
   - Toolbar replaces the overview summary with the **Sibling Rail**:
     - Leading `← All` button (`aria-label="Back to all sections"`, hidden only if the article has a single section).
     - Horizontally scrollable strip of compact section pills for every section in `link_sections` order, showing section title + link count (`History 28`), with the active section marked `aria-current="true"` and scrolled into view smoothly. Subtle left/right scroll fade hints appear when the rail overflows.
     - Clicking any sibling pill immediately switches Level 2 to that section (1 click, no back-out needed).
   - Main SVG canvas lays out **only the active section's links** via `computeSquarifiedLayout`, giving every link maximum area and label legibility.
   - Clicking or pressing `Enter`/`Space` on a link tile in Level 2:
     - If `isDriver && canNavigate`: calls `onHop(link.link_id)` (respecting `pendingActionNodeId` lock; disabled/busy state reflected via `aria-disabled="true"`).
     - Else if `canSuggest()`: calls `onSuggest(link.link_id)`.
     - Else (read-only / finished): updates inspector selection only, no network message.
   - Pressing `Escape` while in Level 2 (when the Display popover and narrow-viewport `Page Links` drawer are closed, and `sections.length > 1`) returns to Level 1 and restores focus cleanly to that section in Level 1.

---

### 6.5 `Page Links`, Teammate Pings & `Matches` Parity

1. **`Page Links` Section Click (`jumpToSection(sectionId)`):**
   - In `article` mode: existing scroll-to-section behavior (unchanged).
   - In `treemap` mode: closes the narrow-viewport `Page Links` drawer if open, zooms Treemap into Level 2 for `sectionId`, highlights the corresponding Sibling Rail pill, and focuses the section stage.
2. **`Page Links` Link Label Click & Teammate Ping `Locate` (`locateLinkInArticle(linkId, opts)`):**
   - In `article` mode: existing scroll + `.is-located` highlight pulse (unchanged).
   - In `treemap` mode: closes the drawer if open, resolves the target tile (below), zooms Treemap into Level 2 for that tile's section, applies `.is-located` highlight pulse (~2.8 s) to the tile `<g class="tm-tile">`, updates the inspector bar (including triggering concept peek), and moves focus to the tile if `moveFocus` is true. Never auto-hops.
   - **Tile resolution** (`locateLinkInArticle(linkId, { sectionId })` gains an optional `sectionId`):
     1. If `sectionId` is given and that section contains a tile with `link_id === linkId`, use it.
     2. Else, if any section contains a tile with `link_id === linkId`, use the first such section (in `link_sections` order).
     3. Else (e.g., a prose anchor ID for a 2nd mention that never appears in `link_sections`), map `linkId` → normalized target via a client-side index built from `link_sections` plus the anchor's `data-link-id` in `#own-article-body`, preferring the tile in `sectionId` if given, otherwise the first section containing that target.
     4. If nothing resolves, do nothing (no error).
   - **Ping toast `Locate`** passes `ping.nav_link_id` and `ping.section_id` (both already present on `teammate_link_ping` suggestions), falling back to `clicked_link_id` only if `nav_link_id` is missing. Article-mode locate behavior is unchanged.
3. **`Page Links` Trailing `Hop` / `Suggest` Buttons:**
   - Unchanged — immediately calls `requestNavigate` / `requestSuggestLink` regardless of whether `Article` or `Treemap` is active.
4. **`Matches` Tab Jump (`onWillJumpToMatch`):**
   - When the player is in `treemap` mode and clicks Prev/Next on a target word in the `Matches` tab, `RaceViewController` automatically switches the view mode back to `article` (updating the toggle buttons) before `TargetMatchesController` scrolls to and highlights the prose occurrence.

---

### 6.6 Tactical Tile States, Docked Inspector & Hover-Intent Concept Peek

1. **Live Tactical State Badges:**
   - Synchronized on `renderOwnArticle` and on every `handleTeammateLinkPing` without rebuilding geometry when only states change (class/attribute patch on existing tile nodes):
     - `is-visited` (`↺`): already visited on the team's active path.
     - `is-dead-end` (`✕`): explored and rolled back (dead-end branch).
     - `is-suggested` (`★`): suggested by a teammate Viewer on the current node. **Section-scoped, matching `Page Links`:** only the tile whose `link_id === suggestion.nav_link_id` (i.e., in `suggestion.section_id`) is starred; the same target's tiles in other sections are not.
     - `is-visited` and `is-dead-end` are **page-wide** (keyed by `link_states[link_id]`, which the server already resolves per target), so every tile of that target carries the cue.
     - `is-located`: active locate pulse from `Page Links` or ping toast.
2. **Docked Bottom Inspector Bar (`#treemap-inspector`):**
   - Fixed compact height at the bottom of `#own-treemap-view` (zero layout shift when hovering tiles).
   - Idle state: subtle contextual prompt (`"Hover or focus a tile to inspect · Click any section to zoom in"` in Level 1; `"Click any tile to hop"` for Driver or `"Click any tile to suggest"` for Viewer in Level 2).
   - Active tile state displays:
     - **Label** (and `(Canonical Title)` suffix when piped label differs from `target_title`)
     - **Section pill** + **Occurrence count** (`×14 across page`)
     - **Status badges** (`Visited`, `Dead end`, `Suggested by <Name>`)
     - **1-line Concept Peek description** (populates asynchronously below/beside the title; gracefully omits if article has no description or request fails).
3. **Hover-Intent Concept Peek (Reusing `previews.js`):**
   - Triggered on `pointerenter` or `focus` of any link tile (both Level 1 and Level 2).
   - If the preview for `target_title` is already cached in `previews.js`, displays immediately.
   - Otherwise, waits **350 ms** (hover-intent debounce) before calling `fetchArticlePreview(target_title, { signal })`.
   - Moving to another tile, leaving the canvas, zooming out, switching to `Article`, or loading a new article cancels the pending timer and aborts any in-flight `AbortController` so rapid cursor sweeps trigger **zero** wasted `/api/wiki/preview` requests.
   - **Rate-limit backoff:** `/api/wiki/preview` is limited to 120 requests/min per client IP (`main.py`), and players on one office network share an IP. On an HTTP `429` (or network error), the peek fails silently (inspector shows metadata without a description) and further peek fetches are suspended for **30 s**; cached descriptions continue to display during the backoff. `previews.js` gains a minimal way to surface the `429` status (e.g., returning `{ rateLimited: true }`) without changing existing callers' behavior.

---

### 6.7 Compact `Display` Popover (`Sections | Monochrome`, `Balanced | Exact`)

- Trigger button: `<button type="button" id="btn-treemap-display" aria-expanded="false" aria-controls="treemap-display-popover">Display</button>` in the treemap toolbar.
- Popover contains exactly **2 segmented controls**, persisted in `sessionStorage`:
  1. **Color** (`wiki_chase_treemap_color`):
     - `Sections` *(default)*: Curated 8-hue muted editorial categorical palette (assigned deterministically by section index modulo 8, e.g., warm stone, sage, dusty blue, sand, muted terracotta, soft plum, mist teal, ochre) combined with 4 subtle lightness/tint prominence tiers (`tm-tier-0`..`tm-tier-3` based on relative `term_count` within the page). High-contrast ink text (`>= 4.5:1` WCAG AA) + distinct border/badge treatments for `★ suggested`, `↺ visited`, `✕ dead-end`.
     - `Monochrome`: Neutral paper/slate architectural section frames with 4 ink-wash tonal tiers encoding `term_count`; saturated accent colors reserved strictly for `★ suggested`, `↺ visited`, `✕ dead-end`, and `.is-located`.
  2. **Scale** (`wiki_chase_treemap_scale`):
     - `Balanced` *(default)*: `term_count^0.65` perceptual area scaling.
     - `Exact`: Linear `term_count` area scaling.
- Switching Color updates CSS classes on the treemap root immediately (zero layout recompute).
- Switching Scale immediately recomputes the squarified layout and re-renders tiles in-place (preserving current Level 1/Level 2 section).
- Closes on outside click, `Escape`, or clicking the trigger again, returning focus to `#btn-treemap-display`.

---

## 7. Code Style & Conventions

Follow existing backend (Python 3.12+, strict typing, Pydantic `extra="forbid"`, Ruff rules `E,F,I,B,UP,S`) and frontend (vanilla ES modules, no build step, strict CSP, accessible ARIA attributes) conventions:

```javascript
// CSP-safe SVG construction (zero inline styles; geometry via attributes, styling via classes)
const tileGroup = document.createElementNS(SVG_NS, "g");
tileGroup.setAttribute("class", classes.join(" "));
tileGroup.setAttribute("data-link-id", link.link_id);
tileGroup.setAttribute("data-section-id", section.section_id);
tileGroup.setAttribute("role", "button");
// Roving tabindex: only the current focus target in the active level is tabbable
tileGroup.setAttribute("tabindex", link.link_id === this.focusTargetId ? "0" : "-1");
tileGroup.setAttribute("aria-label", buildTileAriaLabel(link, section, state));

const rect = document.createElementNS(SVG_NS, "rect");
rect.setAttribute("x", String(box.x));
rect.setAttribute("y", String(box.y));
rect.setAttribute("width", String(box.width));
rect.setAttribute("height", String(box.height));
tileGroup.appendChild(rect);
```

---

## 8. Testing Strategy

1. **Backend Unit Tests (`tests/test_wiki_sanitizer.py`):**
   - Whole-page occurrence count includes both linked and unlinked mentions (`"Sudan"` linked once + 4 plain-text mentions → `term_count == 5`).
   - Cross-section duplicate links receive the exact same whole-page `term_count` in every section where they appear.
   - Case-insensitivity, whole-word boundaries (`"art"` does NOT match `"article"` or `"heart"`), possessive handling (`"Sudan's"` matches `"Sudan"`), and parenthetical disambiguator handling (`"Mercury (planet)"` counts `"Mercury"`).
   - Minimum floor of `1` even when a piped label and canonical title occur 0 times in plain text.
   - **Canonical-first rule:** a generic piped label (`[[Second Sudanese Civil War|war]]` on a page with many "war" mentions) uses the canonical count, not the label count; the label is used only when the canonical/base title occurs 0 times.
   - Overlapping multi-word phrases (`"United States"` and `"United States Army"`) counted independently without regex masking.
   - **Added-latency guard:** on a synthetic mega-article (~10,000 words, 500 links), the term-counting step adds **< 50 ms** over sanitization with counting disabled (measured as the median of several runs to avoid flakiness).
   - WebSocket payload test (`tests/test_api_and_ws.py`): verify `own_article` includes integer `term_count >= 1` on every item in `link_sections`.
2. **Frontend Layout & Behavior Verification:**
   - `tests/js/treemap_layout.test.mjs` (run with `node --test tests/js/`) importing `treemap_layout.js` directly and verifying `computeSquarifiedLayout` invariants: area conservation, non-overlapping bounds inside container, deterministic ordering, `Balanced` vs `Exact` weighting, empty/1-item/500-item edge cases.
   - `node --check` on all `src/wiki_chase/static/js/*.js`.
   - Live browser verification (Playwright / Chrome DevTools) testing:
     - `Article | Treemap` toggle & hop persistence
     - Level 1 → Level 2 2-step Spotlight Zoom (confirming Level 1 clicks never hop)
     - Sibling Rail 1-click switching + `← All` / `Escape` exit
     - Driver hop & Viewer suggest from Level 2 tiles
     - `Page Links` section jump & link locate, ping-toast `Locate` resolving to the suggested section's tile, section-scoped `★`, + `Matches` auto-switch back to `Article`
     - Keyboard: one Tab stop for the canvas, arrow-key roving in Level 1 and Level 2, `Escape` exit
     - Empty-state message on a page with zero links
     - Preview `429` → silent degradation + 30 s backoff
     - `Display` popover (`Sections`/`Monochrome`, `Balanced`/`Exact`)
     - Hover-intent preview peek & CSP zero-violation console check
     - WCAG AA contrast & keyboard navigation checks

---

## 9. Boundaries

- **Always:**
  - Keep strict CSP compliance (`style-src 'self'`, `script-src 'self'`; zero inline styles or scripts).
  - Run `.venv/bin/pytest`, `.venv/bin/ruff check src tests`, and `node --check` on all JS files before finishing any task.
  - Keep `ArticleLinkItem.term_count >= 1` and identical across cross-section duplicates of the same `target_norm`.
  - Preserve all existing `Article` view, `Page Links`, `Matches`, and `Follow Driver` behaviors with zero regressions.
- **Ask first:**
  - Adding any Python or JavaScript dependency (plan assumes zero new dependencies).
  - Changing WebSocket message types or existing `own_article` field names.
  - Changing the server rate-limit budget for `/api/wiki/preview` if hover-intent peek ever triggers limits.
- **Never:**
  - Add keyword search/filter inputs to the Treemap or `Page Links` (violates core Wiki Chase rules).
  - Trigger a hop or suggestion on a Level 1 full-page overview click (violates 2-step safety rule).
  - Fetch `/api/wiki/preview` eagerly for all links on page load (must remain hover/focus-intent gated).
  - Skip or delete failing tests or add `@ts-ignore` / `ruff` suppressions without explicit approval.

---

## 10. Success Criteria

1. **Accurate 2-layer data model:** Every `ArticleLinkItem` in `own_article.link_sections` includes `term_count >= 1` equal to whole-page whole-word occurrences (linked + unlinked), identical across every section where that link appears, and top-layer sections match `Page Links` 1:1.
2. **Playable 2-step Spotlight Treemap:** Players can toggle `Article | Treemap` locally during `RACING`, stay in Treemap across hops, click any section in Level 1 to zoom into Level 2 without accidental hops (landing on the clicked tile), switch sections in 1 click via the Sibling Rail, return via `← All` or `Escape`, and hop (Driver) or suggest (Viewer) by clicking tiles in Level 2 — fully operable by keyboard with a single Tab stop for the canvas.
3. **Full `Page Links` & `Matches` parity:** Section jumps in `Page Links` zoom that section in Treemap; link locates in `Page Links` (and teammate ping `Locate` buttons) zoom to the owning section and pulse the matching tile without hopping; `Hop`/`Suggest` buttons work identically; `Matches` jumps smoothly switch back to `Article`.
4. **Tactical cues & Hover-Intent Peek:** Tiles reflect `visited ↺`, `dead-end ✕`, and `suggested ★` live (including on teammate pings); the docked inspector shows full tile metadata and loads a cached 1-line Wikipedia description after ~350 ms dwell with clean abort-on-leave.
5. **Display options:** The compact `Display` popover toggles `Sections | Monochrome` and `Balanced | Exact` locally, persisted in `sessionStorage`, with WCAG AA contrast verified in both color modes.
6. **Performance & Security:** Zero CSP console errors, zero external dependencies, fast mega-article sanitization and resize reflow, and all automated backend/frontend tests and linters pass.

---

## 11. Out of Scope (Deferred)

- **Cross-section hub highlighter** (hovering a tile illuminates all instances of that link across every section) — captured in [docs/BACKLOG.md](../../BACKLOG.md) (#11).
- **Full Settings panel** (custom palettes, label font-size sliders, hover-delay configuration) — deferred; the 2-toggle `Display` popover covers the core choices cleanly.
- **Treemap in `PAGE_PICK` or `REVEAL`** — out of scope for V1; race navigation is the primary job.
- **Treemap-specific `Matches` highlighting** — clicking a `Matches` jump switches back to `Article`.
- **Team-synced treemap zoom/view mode (`Follow Driver`)** — views stay independent per player.
- **Subsections (>2 hierarchy layers) or keyword search/filtering** — explicitly excluded by Issue #20 and Wiki Chase game rules.

---

## 12. Open Questions

None blocking. The 5 assumptions at the top encode the resolutions to the Phase 3 open questions (section weight under `Balanced`, SVG rendering for strict CSP, horizontal scrolling Sibling Rail, desktop-first scope with a touch extension seam, and single-section Level 2 shortcut).

**Non-blocking (future iteration):** Touch interaction model once mobile becomes a design target — e.g., long-press → `inspectTile`, tap → `activateTile`. The V1 inspect/activate separation (Assumption 4) is the only preparation required.
