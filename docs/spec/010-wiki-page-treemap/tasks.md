# Tasks: Wiki Page Treemap View (010)

**Plan:** [plan.md](./plan.md) · **Spec:** [SPEC.md](./SPEC.md)

---

## Task 1: Backend Whole-Page Term Counting (`term_count`)

**Description:** Add `term_count: int` (`>= 1`) to `ArticleLinkItem` and implement single-pass token-indexed whole-page occurrence counting in `wiki_sanitizer.py` following the canonical-first + label-fallback + cross-section-invariant rules (SPEC §6.1).

**Acceptance criteria:**
- [x] `ArticleLinkItem` exposes `term_count: int = Field(default=1, ge=1)` and serializes it in `own_article.link_sections`.
- [x] Whole-page count includes linked + unlinked mentions, handles case-insensitivity, whole-word boundaries, English possessives (`'s`/`’s`), parenthetical disambiguators (`Mercury (planet)`), overlapping multi-word phrases, and canonical-first (ignoring generic piped labels when canonical > 0).
- [x] Cross-section duplicates of the same normalized target receive the exact same `term_count >= 1`.
- [x] Added median latency on a 10,000-word / 500-link synthetic article is `< 50 ms`.

**Verification:**
- [x] Tests pass: `.venv/bin/pytest tests/test_wiki_sanitizer.py tests/test_api_and_ws.py`
- [x] Lint passes: `.venv/bin/ruff check src tests`

**Dependencies:** None  
**Files likely touched:** `src/wiki_chase/models.py`, `src/wiki_chase/wiki_sanitizer.py`, `tests/test_wiki_sanitizer.py`, `tests/test_api_and_ws.py`  
**Estimated scope:** Medium (4 files)

---

## Task 2: Pure Squarified Treemap Layout Engine (`treemap_layout.js`)

**Description:** Implement the DOM-free Bruls–Huizing–van Wijk squarified treemap layout, `Balanced`/`Exact` weight transforms, and reading-order sorting helper in `treemap_layout.js` with full Node unit tests (SPEC §6.3.1–2).

**Acceptance criteria:**
- [x] `weightFor(termCount, scale)` returns `Math.pow(Math.max(1, n), 0.65)` for `"balanced"` and `Math.max(1, n)` for `"exact"`.
- [x] `computeSquarifiedLayout(items, rect)` conserves total area, produces strictly non-overlapping rectangles inside `rect`, sorts deterministically descending by weight, and safely handles 0, 1, equal-weight, extreme-skew, and 500-item inputs plus zero-size containers.
- [x] `sortReadingOrder(placedItems)` orders rectangles predictably for arrow-key navigation.

**Verification:**
- [x] Tests pass: `node --test tests/js/treemap_layout.test.mjs`
- [x] Syntax check: `node --check src/wiki_chase/static/js/treemap_layout.js`

**Dependencies:** None  
**Files likely touched:** `src/wiki_chase/static/js/treemap_layout.js`, `tests/js/treemap_layout.test.mjs`  
**Estimated scope:** Small (2 files)

---

## Checkpoint 1: Foundation Verified
- [x] `.venv/bin/pytest` passes with zero regressions
- [x] `.venv/bin/ruff check src tests` passes
- [x] `node --test tests/js/` passes

---

## Task 3: Preview 429 Surface + Treemap UI, SVG Renderer & CSS

**Description:** Add synchronous cache read & HTTP 429 signal to `previews.js`; add the `Article | Treemap` toggle and Treemap container markup to `room.html`; build `TreemapController` in `treemap.js` (2-step Spotlight Zoom, Sibling Rail, roving-tabindex keyboard nav, live state patching, docked inspector + 350 ms hover-intent peek with 30 s 429 backoff, compact `Display` popover, empty state, `ResizeObserver`); and style everything CSP-safely with WCAG AA palettes in `styles.css` (SPEC §6.2–6.7).

**Acceptance criteria:**
- [x] Zero inline `style="..."` or `element.style.*` mutations (strict `style-src 'self'` CSP compliance).
- [x] Level 1 renders 2-layer sections + links; clicking a tile zooms Level 2 with that exact tile focused & inspected; clicking a section header/frame selects the largest tile; Level 1 never triggers hop/suggest.
- [x] Level 2 shows clickable Sibling Rail (`← All` + scrollable pills with fade hints), activates hop/suggest on tile click/`Enter`/`Space` (respecting permissions & busy lock), and exits via `← All` or `Escape`.
- [x] Single-section articles open directly in Level 2; 0-link articles show the empty-state message.
- [x] One Tab stop for the SVG canvas with arrow-key roving in Level 1 and Level 2.
- [x] `Display` popover switches `Sections | Monochrome` and `Balanced | Exact` persisted in `sessionStorage`, closing on outside click/`Escape` with focus restored.
- [x] Hover/focus-intent concept peek shows cached previews immediately, debounces uncached fetches by 350 ms, aborts on leave/zoom/switch/hop, and backs off silently for 30 s on HTTP 429.

**Verification:**
- [x] Syntax check: `for f in src/wiki_chase/static/js/*.js; do node --check "$f"; done`
- [x] Backend tests still pass: `.venv/bin/pytest`

**Dependencies:** Tasks 1, 2  
**Files likely touched:** `src/wiki_chase/static/js/previews.js`, `src/wiki_chase/templates/room.html`, `src/wiki_chase/static/js/treemap.js`, `src/wiki_chase/static/css/styles.css`  
**Estimated scope:** Medium (4 files)

---

## Task 4: Cross-View Race Workspace Integration (`race.js`, `link_nav.js`)

**Description:** Wire `TreemapController` into `RaceViewController` and `LinkNavigator` so `Article | Treemap` persists locally across hops, `Page Links` section jumps & link locates work identically in both views, ping-toast `Locate` resolves to the suggested section's tile, `Matches` auto-switches back to `Article`, and `Follow Driver` scroll sync stays scoped to `Article` mode (SPEC §6.2, §6.5, §6.6).

**Acceptance criteria:**
- [x] `Article | Treemap` toggle defaults to `Article`, persists in `sessionStorage` across hops, and resets Treemap zoom on each new article.
- [x] `Page Links` section clicks zoom Level 2 in Treemap mode; link label clicks zoom + pulse `.is-located` tile without hopping; `Hop`/`Suggest` buttons act immediately.
- [x] Ping-toast `Locate` passes `ping.nav_link_id` and `ping.section_id`, resolving cleanly even if `clicked_link_id` was a secondary prose anchor.
- [x] `is-suggested` (`★`) is section-scoped (`nav_link_id`); `is-visited` (`↺`) and `is-dead-end` (`✕`) are page-wide.
- [x] Clicking Prev/Next in `Matches` while in Treemap mode switches back to `Article` and scrolls to the match.
- [x] `Follow Driver` caches incoming ratios while in Treemap mode and applies on switch back to `Article`.

**Verification:**
- [x] Syntax check: `for f in src/wiki_chase/static/js/*.js; do node --check "$f"; done`
- [x] Full backend + JS unit suite passes: `.venv/bin/pytest && node --test tests/js/`

**Dependencies:** Task 3  
**Files likely touched:** `src/wiki_chase/static/js/race.js`, `src/wiki_chase/static/js/link_nav.js`  
**Estimated scope:** Small (2 files)

---

## Checkpoint 2: Live Browser Verification
- [x] Start local uvicorn server and verify end-to-end in real Chrome/Playwright:
  - Toggle `Article | Treemap` & hop persistence
  - Level 1 → Level 2 2-step zoom (no Level 1 hops, clicked tile selected in Level 2)
  - Sibling Rail 1-click switch, `← All`, `Escape`
  - Driver hop & Viewer suggest from Level 2 tiles
  - `Page Links` section jump, link locate, ping-toast `Locate`, section-scoped `★`, `Matches` auto-switch
  - Keyboard single Tab stop + arrow-key roving
  - Empty-state page, `Display` popover (`Sections`/`Monochrome`, `Balanced`/`Exact`)
  - Hover-intent preview peek + HTTP 429 30 s silent backoff
  - Zero console / CSP errors & WCAG AA contrast verified

---

## Task 5: Multi-Axis Code Review, Simplification & Final Docs

**Description:** Run `code-review-and-quality` (correctness, readability, architecture, security, performance, accessibility) and `code-simplification`, remediate any findings, re-verify all tests/linters/browser checks, and finalize `SPEC.md` (`Status: implemented`), `tasks.md`, and `docs/spec/README.md`.

**Acceptance criteria:**
- [x] Multi-axis review and accessibility audit completed with all actionable findings resolved.
- [x] Code simplification pass preserves behavior while removing unnecessary complexity.
- [x] `.venv/bin/pytest`, `.venv/bin/ruff check src tests`, `node --check`, and `node --test tests/js/` all pass cleanly.
- [x] `SPEC.md`, `tasks.md`, and `docs/spec/README.md` updated to reflect implemented & verified status.

**Dependencies:** Checkpoint 2  
**Files likely touched:** Any files refined during review + `docs/spec/010-wiki-page-treemap/SPEC.md`, `docs/spec/010-wiki-page-treemap/tasks.md`, `docs/spec/README.md`  
**Estimated scope:** Medium
