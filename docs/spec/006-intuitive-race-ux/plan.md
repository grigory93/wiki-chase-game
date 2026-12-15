# Implementation Plan: Intuitive Race UX, Scout-First Navigation, Rival Telemetry & Wikipedia Previews (V4)

Source spec: [docs/spec/006-intuitive-race-ux/SPEC.md](./SPEC.md)

## Overview

Implement five dependency-ordered slices across the Wiki Chase backend (`models.py`, `wiki_client.py`, `wiki_sanitizer.py`, `access_gate.py`, `room_manager.py`, `ws_manager.py`, `main.py`) and frontend (`index.html`, `room.html`, `styles.css`, `previews.js`, `trace.js`, `link_nav.js`, `race.js`, `app.js`), using strict TDD (red-green-refactor), zero new dependencies, strict CSP compliance, real multi-tab Chrome verification, and targeted specialist agent reviews before opening a PR.

## Architecture Decisions

1. **Same-Host MediaWiki Action API Previews + Guest Access-Gate Allowlisting (`wiki_client.py`, `access_gate.py`):**
   - Query `https://en.wikipedia.org/w/api.php` (`prop=pageprops|pageimages|description|extracts`) on the existing `MediaWikiClient._http` pool instead of adding a second upstream host, keeping SSRF allowlists (`ALLOWED_HOSTS = {"en.wikipedia.org"}`) and `_sanitize_img_src` (`https://upload.wikimedia.org`) unified.
   - Subclass `WikiNotFoundError(WikiClientError)` so missing/invalid/non-ns0 preview lookups return `404 ARTICLE_NOT_FOUND` while real upstream errors continue returning `502 WIKI_UPSTREAM_ERROR`.
   - Add `"/api/wiki/preview"` to `access_gate._WIKI_API_PATHS` and use a dedicated `preview_rate_limiter` (`120/min` per IP) so invited guests on Cloud Run never hit `401` or `429` starvation.

2. **Zero-Delay On-Demand HTTP Preview Caching (`previews.js`, `wiki_client.py`):**
   - Fetch previews on demand via `GET /api/wiki/preview` (backed by a client-side `Map` cache in `previews.js` and `MediaWikiClient._preview_cache` on the server, pre-warmed by `/api/wiki/random` and `PAGE_PICK` selection). This keeps `_prepare_countdown` instantaneous, emits zero extra `room_state` WebSocket frames (preserving existing WS frame-sequence tests), and structurally prevents any `PAGE_PICK` secret leakage.

3. **Zero-Pass Per-Anchor Section/Label Indexing & Per-Team `resolved_redirects` (`wiki_sanitizer.py`, `models.py`, `ws_manager.py`):**
   - Buffer bucket links and assign `link_labels`, `link_section_ids`, `section_primary_links`, and `section_prose_links` during the final non-empty section loop in `_extract_link_sections` (staying synced across empty `<h2>` tags). Every prose `a.wiki-link` (including 2nd+ duplicates) resolves its exact `section_id`, `label`, `nav_link_id`, and sibling `prose_link_ids` in O(1).
   - Store `resolved_redirects` on `TeamState` (seeded cleanly with URL-extracted `start_alias_norm` on `start_race` without exposing `target_title` aliases, plus per-team `navigate` redirects) and compute sparse `link_states` (`visited` strictly overriding `dead_end`) in `_own_article_payload`.

4. **Drift-Free, Benign-Race-Safe Teammate Link Pinging (`room_manager.py`, `ws_manager.py`):**
   - Treat `suggest_link` arriving on a stale `expected_node_id` or post-race phase transition as a benign `None` no-op (like `relay_scroll`), preventing disruptive `#own-pane-error` banners or scroll-resetting `own_article` resyncs.
   - Cap `TeamState.suggestions` at 8 items (FIFO) and emit the full authoritative `suggestions` list inside every team-only `teammate_link_ping` frame and `_own_article_payload` so live and reconnecting teammates never drift.

5. **Modular `previews.js` + WCAG 1.4.13 / CSP-Safe Overlays (`previews.js`, `trace.js`, `styles.css`):**
   - Extract preview cards, `PagePickPreviewController`, and the dual-trigger (`pinnedTrigger` + `(hover: hover)` hover-intent) `RoutePreviewPopoverController` into `static/js/previews.js` to keep `app.js` cleanly bounded.
   - Add `floatingInspector` mode to `renderTraceSvg`: `#view-reveal` retains permanent `.reveal-trace-inspector` bars, while `#view-race` overhangs `#inspector-own` *below* `#minimap-own-box` (`z-index: 37`, 140ms hover bridge, `Escape` dismiss) so it never covers SVG rollback nodes or triggers `pointerleave` flicker.
   - Style `progress#hop-progress:indeterminate` via separate `::-webkit-progress-bar` and `::-moz-progress-bar` rules at `z-index: 35` so the bar renders visibly across Chrome, Safari, and Firefox without `#link-nav-panel` occlusion.

## Dependency Graph

```text
Task 1: Wikipedia Article Previews & Access Gate (wiki-previews)
  models.py + wiki_client.py + access_gate.py + main.py + fakes.py
    │
    ▼
Task 2: Non-Blocking Route Previews, Rival Pace Metrics & Per-Team link_states
  wiki_sanitizer.py + models.py + room_manager.py + ws_manager.py + main.py
    │
    ▼
Task 3: Teammate Link Suggestions (suggest_link -> teammate_link_ping)
  models.py + room_manager.py + ws_manager.py + main.py
    │
    ▼  [Checkpoint 1: Backend TDD & Privacy Suite Green]
    │
Task 4: Decluttered HTML Shell, previews.js, Full-Width Own Trace & Rival Telemetry HUD
  index.html + room.html + previews.js + trace.js + app.js + styles.css
    │
    ▼
Task 5: Scout-First Page Links, Visited/Dead-End/Suggested Badges & Opt-In Viewer Scroll
  link_nav.js + race.js + styles.css + test_api_and_ws.py + test_security.py
    │
    ▼  [Checkpoint 2: Full Suite + Live Multi-Tab Chrome Verification]
    │
Task 6: Specialist Agent Reviews, Code Simplification & PR Shipping
```

## Task List

### Phase 1: Backend Contracts, Previews, Telemetry & Link Pings
- [x] Task 1: Wikipedia article previews, `/api/wiki/preview`, and guest access-gate allowlisting (TDD)
- [x] Task 2: Non-blocking route/pick preview hydration, rival pace telemetry, and per-team `link_states` (TDD)
- [x] Task 3: Teammate `suggest_link` validation, FIFO cap, and team-scoped `teammate_link_ping` relay (TDD)

### Checkpoint 1: Backend Foundation Verified
- [x] All backend unit, privacy, access-gate, and security tests pass; `ruff` clean

### Phase 2: Frontend Declutter, Previews, Full-Width Trace & Scout-First Navigation
- [x] Task 4: Decluttered Landing/Room shell, `previews.js`, full-width Own Trace floating inspector, and Rival Telemetry HUD
- [x] Task 5: Scout-first `Page Links`, visited/dead-end/suggested badges, opt-in `Follow Driver` scroll, and DOM/CSP contract tests

### Checkpoint 2: Full Suite & Real Browser Verification
- [x] Full `pytest`, `ruff`, CSP, DOM ID parity, and ES syntax checks pass
- [x] Live multi-tab Chrome verification at `1440×900` and `320×568` passes with zero console errors

### Phase 3: Specialist Audits, Code Simplification & PR
- [x] Task 6: Targeted reviews (`code-reviewer`, `test-engineer`, `accessibility-auditor`, `security-auditor`), code simplification pass, doc status updates, atomic commits, and GitHub PR

## Risks and Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Production passcode gate blocks `/api/wiki/preview` for guest Drivers (`401`) | High | Add `"/api/wiki/preview"` to `access_gate._WIKI_API_PATHS` and test with guest cookie in `test_access_gate.py` |
| Upstream preview fetch eats 3s `COUNTDOWN` window | High | Fetch previews on-demand via `GET /api/wiki/preview` backed by `previews.js` `Map` + `MediaWikiClient._preview_cache` with progressive monogram fallback |
| Blink/WebKit `<progress:indeterminate>` with `appearance: none` renders `0px` fill | Med | Animate `progress:indeterminate::-webkit-progress-bar` and `::-moz-progress-bar` separately at `z-index: 35`; verify non-zero painted indicator in Chrome |
| Floating `#inspector-own` causes hover-flicker or hides under `#link-nav-panel` | Med | Overhang `#inspector-own` below `#minimap-own-box` inside `.minimap-panel` (`z-index: 36/37`) with 140ms hover bridge and `Escape` dismiss |
| In-flight Viewer `suggest_link` during Driver hop triggers red error banner & resync | Med | Return `None` no-op on stale `expected_node_id` / phase transition; reject only forged `link_id`s on active node |
| Strict CSP test forbids `.style` in JS and `style=` in HTML/SVG | High | Zero `.style` accesses; use CSS classes, `[hidden]`, and CSS rules exclusively |
