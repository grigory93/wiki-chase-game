# Implementation Plan: Wiki Chase Focused Game UI/UX Redesign — V2

**Source Spec:** [SPEC.md](./SPEC.md) (Iteration `002-v2-focused-ui-ux`)  
**Base Iteration:** [001-v1-core-game/SPEC.md](../001-v1-core-game/SPEC.md)

---

## 1. Overview

This plan executes the V2 UI/UX redesign of **Wiki Chase**, replacing V1's cramped 50/50 split-screen opponent prose view, four stacked chrome bars, overlapping trace labels, and flat prototype styling with an **Elevated Editorial-Game** experience while keeping the test suite and runtime working after **every single task**:

1. **Outside-In Backend Cleanup & Section Link Index (`room_manager.py`, `ws_manager.py`, `main.py`, `models.py`, `wiki_sanitizer.py`):** First remove `opponent_article`/`opponent_click_flash`/`opponent_scroll` WebSocket frames so nothing reads `article.opponent_html`, then delete `opponent_html` and `_build_opponent_html`, harden `<section>`-wrapped reference stripping and self-link/empty-anchor filtering, and extract post-allowlist `link_sections` (`Overview`, lead `Quick Facts`, and body `<h2>` sections) projected JSON-safely in `own_article`.
2. **Bottom-Up Trace Module, Design System & Atomic Room Cutover (`trace.js`, `styles.css`, `index.html`, `room.html`, `link_nav.js`, `race.js`, `app.js`):** First upgrade `trace.js` backward-compatibly with midpoint-gutter arrows, column-parity labels, AA dead-end contrast, interactive ancestor rollback, and visibility-aware pixel clamping (`clampAndScrollTrace`). Next land the complete Elevated Editorial-Game CSS design system, redesigned Landing page, `README.md`, and static CSP/storage security tests. Finally perform an atomic 4-file Room Workspace cutover (`room.html`, `link_nav.js`, `race.js`, `app.js`) so no task ever leaves dangling DOM IDs.

---

## 2. Dependency Graph & Zero-Breakage Build Order

```text
Task 1: Strip Opponent WS Frames & 3-Player Scroll Test (room_manager.py, ws_manager.py, main.py, test_api_and_ws.py)
       │  [pytest 100% green; ws_manager no longer reads article.opponent_html]
       ▼
Task 2: Schema, Opponent Redactor Removal & Section Link Extractor (models.py, wiki_sanitizer.py, ws_manager.py, fakes.py, tests)
       │  [pytest 100% green; own_article emits JSON-safe link_sections & unique_link_count]
       ▼
Task 3: Non-Overlapping Interactive SVG Trace Renderer (trace.js)
       │  [backward-compatible with existing DOM; visibility-aware textLength clamping & cache invalidation]
       ▼
Task 4: Elevated Editorial-Game CSS, Landing Page, Static Security Checks & Docs (styles.css, index.html, test_security.py, README.md)
       │  [pytest 100% green; zero localStorage, zero data: URIs, zero inline style attributes]
       ▼
Task 5: Atomic Room Workspace Cutover — Templates, Link Navigator, Race & App Controllers (room.html, link_nav.js, race.js, app.js)
       │  [zero intermediate null-DOM state; full V2 UI/UX wired end-to-end]
       ▼
Task 6: Live Multi-Window Browser E2E, Responsive & SVG Bounding-Box Audit (playwright-cli / Chrome DevTools)
       │
       ▼
Task 7: Specialist Subagent Audits (code-reviewer, accessibility-auditor, security-auditor, test-engineer) & Finalization
```

---

## 3. Key Architecture & Design Decisions

### 3.1 Design Contract ("Elevated Editorial Game" — `frontend-ui-engineering`)
- **Screen Job (Race Workspace):** Center gameplay on tactical link discovery toward `Target` while preserving peripheral awareness of both teams' branching paths and match drama.
- **Primary Action:** Click an eligible link in the Left Link Navigator (or inline in prose) to hop immediately, or click Locate (`⌖`) to scroll `#own-scroll` and pulse the link in context before committing.
- **Patterns Rejected:** Generic purple/indigo gradients, dark-mode Wikipedia prose, duplicate breadcrumb/pane-toolbar bars, keyword search inside the link panel, `data:` CSS images, and inline `style="..."` attributes.
- **Viewport Height Scoping:** `showView(name)` sets `document.body.dataset.view = name`. Only `.room-body[data-view="race"]` locks `height: 100dvh; overflow: hidden` (constraining `#own-scroll` cleanly), while `#view-lobby`, `#view-pick`, `#view-reveal`, and `#view-ended` scroll the document naturally at all viewport sizes.

### 3.2 Backend Sanitizer & WebSocket Contract (`api-and-interface-design`)
- **Strict Pydantic Contracts (`models.py`):** `ArticleLinkItem`, `ArticleLinkSection`, and `ArticleData` use `ConfigDict(extra="forbid")`; `ArticleData.opponent_html` is removed.
- **Inline-Safe Text Cleaning & `<section>` Stripping (`wiki_sanitizer.py`):**
  - `_extract_clean_text(tag)` clones/walks inline nodes treating `<br>` as `" "` and concatenating text nodes directly (`get_text("")` equivalent after `<br>` separation), stripping `[\u200b-\u200f\ufeff\u00ad]`, and collapsing `\s+` to `" "`—so `H<sub>2</sub>O` becomes `"H2O"` and `<i>1990</i>s` becomes `"1990s"`.
  - `_strip_excluded_sections(root)` checks flat top-level headings AND `<section>` wrappers by inspecting **only** each `<section>`'s leading direct heading child (`h2` or `div.mw-heading2`), never false-positiving on inner `<h3>`/`<span>` IDs.
  - Anchor rewriting rejects `{"new", "external", "extiw", "mw-selflink", "selflink"}`, canonical self-links (`normalize_wiki_title(target) == normalize_wiki_title(canonical_title)`), and empty `_extract_clean_text(anchor)`.
  - `_extract_link_sections(root, link_map)` runs **after** `_enforce_tag_and_attr_allowlist(root)` and **before** `own_html = root.decode_contents()`, stamping `data-section-id="sec-N"` on qualifying body `<h2>` headings and `data-section-id="sec-infobox"` on the first lead `table.infobox` with `>= 1` eligible link.
- **Full `FakeWikiClient` `custom_html` Support (`tests/fakes.py`):** `_resolve_canonical`, `fetch_article`, `search_titles`, `validate_article`, and `fetch_random_eligible` all support `custom_html: dict[str, str]` alongside default `pages` without shifting default `L1..Ln` IDs.

### 3.3 Visibility-Aware SVG Trace Geometry & Caching (`trace.js`)
- **Colors (WCAG 2.2 AA):** Dead-end dashed edges use `#6b7280` (`4.83:1` on `#ffffff` >= `3:1` SC 1.4.11); dead-end node strokes and label fills use `#4b5563` (`6.78:1` on `#f3f1eb` >= `4.5:1` SC 1.4.3).
- **Midpoint-Gutter Orthogonal Routing & Column-Parity Bands:**
  - Two-pass edge paint (`dead_end` first, active/ancestor/target second), `gutterX = x1 + colStep / 2`, explicit `<polygon>` arrowheads, and strict column parity (`col % 2 === 0` above `cy - r - 9`, `col % 2 === 1` below `cy + r + 17`).
- **Visibility-Aware `textLength` Clamping & Cache Lifecycle:**
  - `showView("race")` and `showView("reveal")` run **before** rendering traces, and `renderRevealView` appends `card` to `treesContainer` **before** calling `renderTraceSvg(svgHost, ...)`.
  - Every `<text>` records `data-max-label-px`. `clampAndScrollTrace(container, { scrollToActive })` runs automatically on visible renders and whenever `#minimap-panel` transitions from `[hidden]` to visible; `clearTraceCache(container)` clears cached signatures on `raceView.reset()`.

### 3.4 Shared Lock, Container Scroll & Responsive Drawer (`link_nav.js`, `race.js`, `app.js`)
- **Shared Deadlock-Free Action Lock:** `RaceViewController` exposes `requestNavigate(linkId)` and `requestRollback(ancestorNodeId = null)` used by prose links, `LinkNavigator`, `#btn-back`, and Your Team Trace `onRollbackToNode`. `pendingActionNodeId` engages only when `sendMessage` returns `true`, and unlocks on `own_article`, `!canNavigate` in `room_state`, `error`, socket `close`, `reset()`, or `5000ms` timeout. `canHop()` checks `isDriver && canNavigate` so Driver double-clicks never fall through to `onLocate`.
- **Container-Relative Scroll & Focus:** Locate and Section Jump calculate scroll offsets via `getBoundingClientRect()` relative to `#own-scroll` (`tabindex="0"`), calling `ownScrollEl.scrollTo` (never `scrollIntoView()`) and `linkEl.focus({ preventScroll: true })` after closing the `< 960px` drawer. Closed panels use `hidden = true` so hidden buttons are never reachable via `Tab`. Scroll-spy tracks body `h2[data-section-id]` positions, defaulting pre-`sec-1` scroll offsets to `sec-overview`.
- **Opponent Status Pill & Lobby/HUD Polish:** `RaceViewController.syncTeamContext({ ownTeamId, oppTeamId, oppFinished, activeHops })` enforces sticky `Finished ✓` precedence and alert priority (`match_point > paths_crossed > rollback > move`). `app.js` renders avatar-initial player chips in Lobby/Assignment, structured `N hops` + `M moves · K back` HUD scoreboards, and full WAI-ARIA 1.2 combobox lifecycle cleanup (including `mousedown` selection, `fetchRandomTitle`, HTTP error, and phase-exit `AbortController` cancellation).

---

## 4. Risks and Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| `getComputedTextLength()` returns `0` if `<svg>` is detached or inside `[hidden]` | High | Un-hide view before rendering, append Reveal cards before `renderTraceSvg`, and run `clampAndScrollTrace` whenever `#minimap-panel` expands. |
| `room_state` arrives before `own_article` on `navigate`/`rollback` | High | Keep `pendingActionNodeId` locked across `room_state` node changes until `own_article` (or `!canNavigate`/error/close/timeout) arrives. |
| `TestClient` `ws.receive_json()` blocks indefinitely when asserting absence of `opponent_*` / `opponent_scroll` frames | Medium | Follow non-broadcast actions with a deterministic sentinel round-trip (e.g. `teammate_scroll` or subsequent `drama_alert` / error check) and assert zero forbidden frames in the drained batch. |
| Strict CSP (`img-src 'self' https://upload.wikimedia.org; style-src 'self'`) | High | Enforce automated static assertions in `tests/test_security.py` checking templates, CSS, and JS for `localStorage`, `data:`, and inline `style=`. |

---

## 5. Verification Checkpoints

1. **Checkpoint 1 — Backend Contract & Sanitizer Verified (After Tasks 1–2):**
   - `.venv/bin/pytest -q`, `.venv/bin/ruff check src tests`, and `.venv/bin/ruff format --check src tests` pass 100%.
2. **Checkpoint 2 — Frontend Redesign & Static Security Verified (After Tasks 3–5):**
   - Full `pytest` suite (including static CSP/inline-style/`localStorage` assertions) passes 100%; all ES modules parse cleanly.
3. **Checkpoint 3 — Live Multi-Window Browser E2E & Specialist Audits Complete (After Tasks 6–7):**
   - Live browser E2E (`320px`, `768px`, `1024px`, `1440px`) confirms `0` console/CSP errors, `0px` horizontal overflow, `0` SVG bounding-box overlaps, working sidebar Hop + Locate, interactive trace rollback, Driver handoff, and clean verdicts from `code-reviewer`, `accessibility-auditor`, `security-auditor`, and `test-engineer`.
