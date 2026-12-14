# Implementation Tasks: Wiki Chase Focused Game UI/UX Redesign — V2

**Source Plan:** [plan.md](./plan.md) · **Source Spec:** [SPEC.md](./SPEC.md)

---

## Phase 1: Backend Protocol Cleanup & Section Link Index (TDD)

- [x] **Task 1: Strip Opponent-Page WebSocket Frames & Verify 3-Player Same-Team Scroll Sync**
  - **Description:** Follow TDD to update `tests/test_api_and_ws.py` first (asserting zero `opponent_article`, `opponent_click_flash`, and `opponent_scroll` frames using deterministic sentinel draining, plus a 3-player match proving `teammate_scroll` reaches same-team Teammate Viewers while opponents receive zero scroll frames), then remove `_opponent_article_payload`, `opponent_article`/`opponent_click_flash`/`opponent_scroll` emissions, `clicked_link_id` on `broadcast_team_article`, and `NavigationResult.clicked_link_id` across `ws_manager.py`, `main.py`, and `room_manager.py`.
  - **Acceptance:**
    - `ws_manager.py` no longer reads `article.opponent_html` or emits `opponent_article`, `opponent_click_flash`, or `opponent_scroll`.
    - 3-player WebSocket test proves Driver `scroll_sync` delivers `teammate_scroll` to same-team Viewer and zero scroll frames to the opposing team.
    - Full test suite passes cleanly after this task.
  - **Verify:** `.venv/bin/pytest -q` and `.venv/bin/ruff check src tests`.
  - **Dependencies:** None.
  - **Files:** `src/wiki_chase/room_manager.py`, `src/wiki_chase/ws_manager.py`, `src/wiki_chase/main.py`, `tests/test_api_and_ws.py`.

- [x] **Task 2: Update `ArticleData` Schema, Remove Opponent Redactor & Extract Section-Grouped Links**
  - **Description:** Follow TDD to update `tests/test_models.py` and `tests/test_wiki_sanitizer.py` first, then update `models.py`, `wiki_sanitizer.py`, `ws_manager.py`, and `tests/fakes.py`. Add `ArticleLinkItem` and `ArticleLinkSection` (`ConfigDict(extra="forbid")`), remove `opponent_html` from `ArticleData` (`extra="forbid"`), delete `_build_opponent_html` and all dead redaction helpers/imports/classes, add `".sidebar"` to `CHROME_SELECTORS`, harden `_strip_excluded_sections` to check leading direct headings of `<section>` wrappers, implement `<br>`-aware `_extract_clean_text` (preserving `H<sub>2</sub>O` / `<i>1990</i>s` without spurious spaces), filter self-links and empty/format-only anchors, extract post-allowlist `link_sections` (`Overview`, lead `Quick Facts` with `data-section-id="sec-infobox"`, and body `<h2>` sections with `data-section-id="sec-N"`) **before** `root.decode_contents()`, project JSON-safe `link_sections`, `outgoing_link_count`, and `unique_link_count` in `_own_article_payload`, and add full `custom_html` support across `FakeWikiClient`.
  - **Acceptance:**
    - `ArticleData` forbids `opponent_html` and populates `link_sections`; `_own_article_payload` serializes `link_sections` via `model_dump(mode="json")` alongside `outgoing_link_count` and `unique_link_count`.
    - Sanitizer strips `<section>`-wrapped `References`/`External links` (without false-positiving on inner `<h3>`/`<span>` IDs), `.sidebar` chrome, self-links, and empty/zero-width anchors, preserves inline word joins (`H<sub>2</sub>O` → `"H2O"`), and stamps `data-section-id` into `own_html`.
    - `FakeWikiClient` preserves default `L1..Ln` numbering while supporting `custom_html` across `fetch_article`, `validate_article`, `search_titles`, and `fetch_random_eligible`.
  - **Verify:** `.venv/bin/pytest -q`, `.venv/bin/ruff check src tests`, and `.venv/bin/ruff format --check src tests`.
  - **Dependencies:** Task 1.
  - **Files:** `src/wiki_chase/models.py`, `src/wiki_chase/wiki_sanitizer.py`, `src/wiki_chase/ws_manager.py`, `tests/fakes.py`, `tests/test_models.py`, `tests/test_wiki_sanitizer.py`.

### Checkpoint 1: Backend Contract & Sanitizer Verified
- [x] `.venv/bin/pytest -q`, `.venv/bin/ruff check src tests`, and `.venv/bin/ruff format --check src tests` pass with zero errors.

---

## Phase 2: Trace Renderer, Elevated Editorial-Game Design System & Atomic Room Cutover

- [x] **Task 3: Implement Midpoint-Gutter Non-Overlapping & Interactive SVG Trace (`trace.js`)**
  - **Description:** Upgrade `static/js/trace.js` backward-compatibly with WCAG 2.2 AA dead-end colors (`#6b7280` dashed edges, `#4b5563` strokes & text), midpoint-gutter orthogonal-rounded branch tracks (`gutterX = x1 + colStep / 2`), explicit `<polygon>` arrowheads, two-pass edge painting (`dead_end` before active/ancestor/target), strict column-parity above/below bands (`col % 2 === 0` above, `col % 2 === 1` below), visibility-aware `getComputedTextLength()` clamping + exported `clampAndScrollTrace(container, options)` and `clearTraceCache(container)`, interactive strict-ancestor rollback groups (`role="group"` on interactive `<svg>`, `32×32px` hit `<rect>`, non-overlapping `<circle class="trace-focus-ring">`), and post-append rendering in `renderRevealView`.
  - **Acceptance:**
    - Edges draw directional `<polygon>` arrowheads through midpoint gutters with zero intersection against any `<text>` label or focus ring across even/odd columns, wide uppercase labels, and multi-branch dead-end trees.
    - Labels rendered while hidden defer `textLength` clamping cleanly until `clampAndScrollTrace` runs on visibility; `renderRevealView` mounts cards in the DOM before calling `renderTraceSvg`.
    - Interactive mode wraps strict ancestor nodes in accessible `role="button"` groups (`32×32px` target) invoking `onRollbackToNode(node.node_id)` and caches signatures including `display_title`, `teamColor`, `showLabels`, `compact`, and `canRollback`.
  - **Verify:** `node --check src/wiki_chase/static/js/trace.js` and `.venv/bin/pytest -q`.
  - **Dependencies:** Task 2.
  - **Files:** `src/wiki_chase/static/js/trace.js`.

- [x] **Task 4: Build Elevated Editorial-Game CSS System, Redesigned Landing Page, Static CSP Checks & Docs**
  - **Description:** Rebuild `static/css/styles.css` and `templates/index.html` with the Elevated Editorial-Game visual system (dark-ink `#0f172a`/`#1e293b` game chrome, warm-paper `#fdfcf9` reading canvas, WCAG 2.2 AA verified tokens, `.room-body[data-view="race"]` `100dvh` viewport scoping, `320px`–`1440px` responsive layout rules including `< 640px` unfloated tables/figures/thumbs and `max-width: 100%` overflow protection, and `prefers-reduced-motion: reduce`), update `README.md` for V2, and extend `tests/test_security.py` to statically enforce zero `localStorage`, zero `data:` CSS URLs, and zero inline `style=` attributes across templates/CSS/JS.
  - **Acceptance:**
    - Landing page features dark-ink brand header, 3-step visual game loop strip, responsive `minmax(min(100%, 300px), 1fr)` cards, tactile mode radio cards with V2 copy, and uppercase monospaced room-code Join input.
    - `styles.css` defines all V2 component styles with zero `data:` URIs and WCAG 2.2 AA verified contrast ratios.
    - `tests/test_security.py` enforces zero `localStorage`, zero `data:` CSS URLs, and zero inline `style=` attributes.
  - **Verify:** `.venv/bin/pytest -q` and `.venv/bin/ruff check src tests`.
  - **Dependencies:** Task 3.
  - **Files:** `src/wiki_chase/static/css/styles.css`, `src/wiki_chase/templates/index.html`, `tests/test_security.py`, `README.md`.

- [x] **Task 5: Atomic Room Workspace Cutover — `room.html`, `link_nav.js`, `race.js` & `app.js`**
  - **Description:** Atomically update `templates/room.html`, create `static/js/link_nav.js`, and refactor `static/js/race.js` and `static/js/app.js`. Remove `#opp-pane`, `.pane-toolbar`, and `.breadcrumb-bar`; add compact responsive Top HUD (structured `N hops` + `M moves · K back` scoreboards, `← Back`, `Links` & `Trace` toggles, Driver role & handoff), `#opp-trace-status` pill, `#link-nav-panel` + `#link-nav-backdrop`, `tabindex="0"` `#own-scroll` with integrated article header (`#own-article-title`, `#own-link-summary`, `#own-source-link`), avatar-initial Lobby/Assignment player chips, mode-aware Countdown label, and WAI-ARIA 1.2 `type="text"` comboboxes (`aria-label` on all 3 listboxes + full close/abort cleanup). Wire shared deadlock-free `pendingActionNodeId` locking (unlocked on `own_article`/error/close/`!canNavigate`/5s), `getBoundingClientRect()` container-scoped Locate/Jump scrolling + `focus({ preventScroll: true })`, `< 960px` drawer `hidden`/`inert` + `matchMedia` sync, `4000ms` user-gesture-only Viewer scroll grace, `showView`-before-render ordering, and `clampAndScrollTrace` on Trace panel expand.
  - **Acceptance:**
    - Zero references to `#opp-pane` or `.breadcrumb-bar` remain; all ES modules parse with zero syntax errors and pass static security assertions in `tests/test_security.py`.
    - `LinkNavigator`, `RaceViewController`, and `app.js` satisfy every functional, responsive, and accessibility requirement in `SPEC.md` §3.2–§3.3.
  - **Verify:** `node --check src/wiki_chase/static/js/link_nav.js src/wiki_chase/static/js/race.js src/wiki_chase/static/js/app.js` and `.venv/bin/pytest -q`.
  - **Dependencies:** Tasks 3, 4.
  - **Files:** `src/wiki_chase/templates/room.html`, `src/wiki_chase/static/js/link_nav.js`, `src/wiki_chase/static/js/race.js`, `src/wiki_chase/static/js/app.js`.

### Checkpoint 2: Full Codebase & Static Security Checks Green
- [x] `.venv/bin/pytest -q`, `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, and JS syntax checks pass 100%.

---

## Phase 3: Live Multi-Window Browser E2E Verification & Specialist Audits

- [x] **Task 6: Live Browser E2E, Responsive & SVG Geometry Verification (`playwright-cli` / Chrome DevTools)**
  - **Description:** Launch a local server backed by a rich multi-section/infobox fixture corpus (wide uppercase titles, lead & mid-article infoboxes, inline `<sub>`/`<i>` links, multi-branch odd/even column dead ends, redirects, and Match Point) and verify end-to-end 2-Team Race (including 3-player Driver handoff & Viewer Locate/scroll grace) and Solo Time-Trial across `320px`, `768px`, `1024px`, and `1440px` viewports using `playwright-cli` / browser tooling. Programmatically assert zero console/CSP errors, zero horizontal overflow, and zero 2D bounding-box intersections between SVG `<text>` labels and edges/arrows/rings/other labels across both live trace (including post-expand clamp) and Reveal; fix any defects uncovered.
  - **Acceptance:**
    - Complete 2-Team match and Solo Time-Trial verified live across multi-window browser sessions with zero console/CSP errors.
    - Programmatic DOM bounding-box audit reports `0` overlaps across trace graphs and `0px` horizontal overflow across `320px`, `768px`, `1024px`, and `1440px`.
  - **Verify:** Live `playwright-cli` / browser E2E checks + screenshots/snapshots + `.venv/bin/pytest -q`.
  - **Dependencies:** Task 5.
  - **Files:** Scratch demo server runner under artifact `scratch/` + any targeted UI/CSS/JS fixes if uncovered.

- [x] **Task 7: Specialist Subagent Audits (`code-reviewer`, `accessibility-auditor`, `security-auditor`, `test-engineer`) & Finalization**
  - **Description:** Run independent fresh-context audits across `code-reviewer`, `accessibility-auditor`, `security-auditor`, and `test-engineer` against `SPEC.md`; remediate all Critical and Required findings; apply a final `code-simplification` check; mark `SPEC.md` `Status: implemented`, check off completed tasks in `tasks.md`, and update `docs/spec/README.md`.
  - **Acceptance:**
    - Zero unresolved Critical or Required findings across all four specialist audits.
    - `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, and `.venv/bin/pytest -v` pass 100%.
  - **Verify:** `.venv/bin/ruff check src tests`, `.venv/bin/ruff format --check src tests`, and `.venv/bin/pytest -v`.
  - **Dependencies:** Task 6.
  - **Files:** Any files touched during audit remediation, `docs/spec/002-v2-focused-ui-ux/SPEC.md`, `docs/spec/002-v2-focused-ui-ux/tasks.md`, `docs/spec/README.md`.
