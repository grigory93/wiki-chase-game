# Implementation Plan: Wiki Page Treemap View (010)

**Source spec:** [SPEC.md](./SPEC.md)  
**Confirmed intent:** [wiki-page-treemap.md](../../intent/wiki-page-treemap.md)  
**Refined concept:** [wiki-page-treemap.md](../../ideas/wiki-page-treemap.md)  
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/20

---

## Overview

Implement a zero-dependency, strict-CSP, 2-layer hierarchical **Treemap view** inside the active `RACING` article pane as a peer alternative to reading Wikipedia prose. The server computes whole-page whole-word `term_count` once during article sanitization and includes it on each `ArticleLinkItem` in `own_article.link_sections`. On the client, a pure DOM-free squarified layout module (`treemap_layout.js`) drives an SVG Spotlight Treemap renderer (`treemap.js`) with a safe 2-step zoom flow, clickable Sibling Rail, full `Page Links` / ping-toast / `Matches` parity, roving-tabindex keyboard navigation, a docked inspector with 350 ms hover-intent Wikipedia previews (with 30 s 429 backoff), and a compact 2-toggle `Display` popover (`Sections | Monochrome`, `Balanced | Exact`).

---

## Architecture & Module Breakdown

### 1. Backend Term Occurrence Counting (`models.py`, `wiki_sanitizer.py`, `ws_manager.py`)
- **`models.py`**: Add `term_count: int = Field(default=1, ge=1)` to `ArticleLinkItem`. `ws_manager.py::_own_article_payload` already calls `section.model_dump(mode="json")`, so `term_count` flows automatically without breaking existing fields.
- **`wiki_sanitizer.py`**: Add `_populate_link_term_counts(root, sections)` invoked once inside `sanitize_wikipedia_html` after `_extract_link_sections`:
  - Extract sanitized plain text (`root.get_text(" ", strip=True)`), strip `_FORMAT_CHARS_RE` and trailing English possessive clitics (`'s`/`’s`), tokenize with `re.findall(r"[^\W_]+", text.lower())`.
  - Build `unigram_counts: Counter[str]` and `token_positions: dict[str, list[int]]` in one linear pass (skipping position indexing for tokens not appearing in any multi-word candidate to stay fast and memory-light).
  - Group `ArticleLinkItem`s by `target_norm = normalize_wiki_title(item.target_title)` so every cross-section duplicate receives the exact same authoritative `term_count`.
  - For each `target_norm`: check canonical title + parenthetical-stripped base title (`Mercury (planet)` → `Mercury`). If `canonical_hits > 0`, use `canonical_hits` and ignore labels; only if `canonical_hits == 0`, fall back to eligible (length > 1, not pure stop-word) displayed labels; clamp to `max(1, ...)`.

### 2. Pure Squarified Layout Engine (`static/js/treemap_layout.js`)
- Zero DOM imports so `node --test tests/js/` imports it directly.
- Exports:
  - `weightFor(termCount, scale)` (`"balanced"` → `Math.pow(Math.max(1, n), 0.65)`, `"exact"` → `Math.max(1, n)`).
  - `computeSquarifiedLayout(items, rect)` implementing deterministic Bruls–Huizing–van Wijk squarification with descending weight sort (stable index tie-break), exact area conservation, non-overlapping bounds, and zero-size safety.
  - `sortReadingOrder(placedItems)` sorting rectangles top-to-bottom (row-quantized) then left-to-right for predictable arrow-key navigation.

### 3. Preview Rate-Limit Signal (`static/js/previews.js`)
- Export `getCachedArticlePreview(title)` (synchronous read from `previewCache` so cached peeks display immediately with 0 ms delay without waiting 350 ms).
- In `fetchArticlePreview(title, { signal })`: return `{ rateLimited: true }` on HTTP `429` (existing callers check `preview?.display_title` / `preview?.description` and gracefully fall back, so zero breaking changes).

### 4. Treemap Renderer & UI (`templates/room.html`, `static/js/treemap.js`, `static/css/styles.css`)
- **`room.html`**:
  - Add compact `Article | Treemap` segmented control (`#btn-view-article`, `#btn-view-treemap`) inside `.article-header .article-meta`.
  - Add `#own-treemap-view` inside `.wiki-pane.own-pane` (sibling to `#own-scroll`, toggled via `hidden`) containing:
    - `.treemap-toolbar`: overview summary (`#treemap-summary`), Level 2 Sibling Rail (`#treemap-sibling-rail` with `← All` + scrollable `.treemap-rail-list` with fade wrappers), and `Display` popover anchor (`#btn-treemap-display` + `#treemap-display-popover` with `Color` and `Scale` segmented toggles).
    - `.treemap-stage-wrap`: `#treemap-svg-host` (SVG stage with `role="group"`, `aria-label`, `aria-describedby="treemap-kbd-help"`), `#treemap-empty` empty state (`"No links on this page. Use Back to return."`), and `.sr-only#treemap-kbd-help`.
    - `#treemap-inspector`: fixed-height docked bottom bar displaying full label/canonical title, section pill, `×N across page`, tactical state pills, and 1-line concept peek description.
- **`treemap.js`**:
  - `TreemapController` with clean internal separation between `inspectTile(linkId)` and `activateTile(linkId)` (future touch extension seam).
  - Pure SVG DOM rendering (`x`, `y`, `width`, `height`, `viewBox`, `<clipPath>`, CSS classes — zero inline `style` attributes).
  - 2-step Spotlight Zoom (Level 1 click on tile zooms to Level 2 with that exact tile focused & inspected; click on section header/frame selects largest tile; Level 1 never hops/suggests; single-section articles open directly in Level 2).
  - Roving `tabindex` keyboard model (1 Tab stop for the SVG canvas; Level 1 navigates sections, Level 2 navigates tiles with arrows/`Home`/`End`, `Enter` on keydown, `Space` preventDefault on keydown + activate on keyup, `Escape` returns to Level 1).
  - Live state patching (`is-visited`, `is-dead-end` page-wide; `is-suggested` section-scoped to `nav_link_id`; `is-located` 2.8 s pulse).
  - Hover/focus-intent concept peek (immediate on cache hit, 350 ms debounce otherwise, `AbortController` cancel on leave/zoom/switch/hop, 30 s silent backoff on HTTP 429 or network error).
  - `Display` popover (`Sections | Monochrome`, `Balanced | Exact`) persisted in `sessionStorage`, with outside-click & `Escape` dismiss restoring focus.
  - `ResizeObserver` (rAF-debounced) responsive reflow.
- **`styles.css`**:
  - Editorial 8-hue muted categorical palette × 4 prominence tiers (`tm-hue-0`..`tm-hue-7`, `tm-tier-0`..`tm-tier-3`) + Monochrome ink-wash tiers (`tm-mode-mono`), all WCAG AA (`>= 4.5:1` text, `>= 3:1` focus/state strokes), distinct non-color glyphs (`★`, `↺`, `✕`), Sibling Rail horizontal overflow fade hints, docked inspector, Display popover, and `prefers-reduced-motion` support.

### 5. Cross-View Integration (`static/js/race.js`, `static/js/link_nav.js`)
- **`link_nav.js`**: Pass `sectionId` in `this.onLocate(item.link_id, { moveFocus: ..., sectionId })` and expose `setActiveSection(sectionId)` so `Page Links` highlights the active zoomed section in Treemap mode too.
- **`race.js`**:
  - Manage `viewMode` (`"article"` | `"treemap"`) persisted in `sessionStorage` (`wiki_chase_article_view_mode`, default `"article"`).
  - Keep `.article-header` visible in both views (move `.article-header` above `#own-scroll` / `#own-treemap-view` or keep a shared pane header bar so Treemap fills 100% of remaining viewport height with zero double scrollbars!).
  - Route `jumpToSection`, `locateLinkInArticle(linkId, { moveFocus, sectionId })`, and ping-toast `Locate` (`ping.nav_link_id`, `ping.section_id`) cleanly in both modes, including prose-anchor-ID → target fallback lookup.
  - Auto-switch to `article` mode in `onWillJumpToMatch` before `TargetMatchesController` scrolls.
  - Guard `applyTeammateScroll` so `Follow Driver` only scrolls while in `article` mode (re-applying `_lastDriverScrollRatio` on switch back to `article` if enabled).

---

## Dependency Order & Checkpoints

1. **Task 1** (Backend `term_count`) — independent foundation
2. **Task 2** (Pure `treemap_layout.js`) — independent foundation
3. **Checkpoint 1:** Backend tests + `ruff` + `node --test tests/js/` green
4. **Task 3** (`previews.js` + `room.html` + `treemap.js` + `styles.css`) — depends on Task 1 & 2
5. **Task 4** (`race.js` + `link_nav.js` cross-view integration) — depends on Task 3
6. **Checkpoint 2:** Full test suite + `node --check` + live browser E2E verification
7. **Task 5** (Multi-axis review + simplification + docs finalize) — depends on Checkpoint 2

---

## Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Strict CSP (`style-src 'self'`) violated by dynamic positioning | High | Pure SVG geometric attributes + CSS classes only; zero `element.style.*` or `style="..."`; verified in live browser console. |
| Double scrollbars or zero-height SVG when toggling views | Medium | Place shared `.article-header` above flex-1 `#own-scroll` / `#own-treemap-view` inside `.wiki-pane`; trigger immediate `ResizeObserver` / layout pass on view switch. |
| Mega-article sanitization slowdown | Medium | Single-pass token index (only index positions of tokens appearing in multi-word candidates); unit test asserts < 50 ms added median latency on 10k-word / 500-link synthetic article. |
| Preview API 429 burst under shared IP | Medium | Immediate cache lookup, 350 ms hover-intent debounce, `AbortController` cancel on leave/hop, silent 30 s backoff on 429. |
| Low text contrast across 8 hues × 4 tiers | Medium | Compute and verify WCAG AA contrast (>= 4.5:1) for every hue/tier fill against `#14181f` ink before finalizing CSS palette. |
| Keyboard Tab trap or 400-stop Tab flood | High | Single roving `tabindex="0"` on active section (Level 1) or active tile (Level 2); arrow keys move focus; verified via browser keyboard walk. |
