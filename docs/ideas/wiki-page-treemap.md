# Wiki Page Treemap View

**Date:** 2026-12-25
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/20
**Confirmed Intent:** [wiki-page-treemap.md](../intent/wiki-page-treemap.md)

## Problem Statement
How might we turn a dense, link-heavy Wikipedia article into a fast, playable 2-layer treemap during a live Wiki Chase race—grounded in the exact sections of `Page Links` and whole-page term prominence—so players can spot conceptual bridges at a glance without losing readability on huge articles or breaking the game's zero-dependency, editorial race workspace?

## Recommended Direction
**Focused Racing Instrument (Direction A): Editorial Squarified Atlas with 2-Step Spotlight Zoom, Hover-Intent Concept Peek, and a Compact 2-Toggle Display Popover.**

Inside the active `RACING` workspace, each player gets a local, hop-persistent **`Article | Treemap`** toggle in the article pane header (defaulting to `Article`). In Treemap mode, the pane renders a zero-dependency, strict-CSP **2-layer squarified treemap** whose top-layer rectangles are the exact `Page Links` sections (`Overview`, `Quick Facts`, body `<h2>` sections) and whose bottom-layer rectangles are the outgoing links inside each section. Each link's weight (`term_count`) is computed once server-side during article sanitization as the case-insensitive, whole-word occurrence count across the full sanitized article text (linked + unlinked mentions, minimum 1, matching canonical target title with label fallback/max), so cross-section duplicates carry the same weight and each section's size is the sum of its links' weights.

Navigation uses a safe **2-step Spotlight Zoom**: Level 1 shows the full-page overview; clicking any section expands it to fill the main canvas while compressing sibling sections into a clickable **Sibling Rail** along the top for 1-click lateral switching (`All Sections` / `Esc` returns to Level 1). Inside Level 2, clicking a link tile immediately **hops** (Driver) or **suggests** (Viewer), while a hover-intent inspector bar (~350ms debounce) displays the tile's full title, section, occurrence count (`×N`), race status (`↺ visited`, `✕ dead-end`, `★ suggested`), and a cached 1-line Wikipedia description via `/api/wiki/preview`. A minimal **`Display` popover** offers just two locally persisted switches—**Color** (`Sections` hybrid muted hue × prominence shade by default, or `Monochrome` signal-first ink) and **Scale** (`Balanced` `count^0.65` perceptual curve by default, or `Exact` linear `count`).

## Key Assumptions to Validate
- [ ] **2-step Spotlight Treemap is genuinely faster to race from than prose on dense articles** — Playtest on medium (~40 links) and mega-articles (*United States*, *World War II*, 400–800+ links) across Desktop and narrow viewports.
- [ ] **Single-pass server term counting stays within the mega-article latency budget** — Benchmark `sanitize_wikipedia_html` on *United States* (~1.5 MB raw HTML) and verify added p50 overhead stays small (< 30–50 ms).
- [ ] **Hybrid section tints + prominence shades preserve WCAG AA contrast for text and tactical states (`★`, `↺`, `✕`, located pulse)** — Audit both `Sections` and `Monochrome` palettes at desktop and narrow widths.
- [ ] **Hover-intent Wikipedia preview peek does not cause API bursts or jank** — Verify ~350 ms debounce, cancellation on pointer leave/blur/hop, and `previews.js` client cache reuse under rapid cursor sweeps.
- [ ] **`Page Links` parity feels seamless in both views** — Verify section jump zooms the section, link label click zooms + highlights the tile without hopping, and Hop/Suggest buttons act immediately.

## MVP Scope
**In scope:**
- **Backend (`models.py`, `wiki_sanitizer.py`, `ws_manager.py`):** Add `term_count: int` to `ArticleLinkItem`, compute whole-page whole-word occurrence counts in a single fast pass during sanitization, and serialize `term_count` in the `own_article` payload (cached inside `ArticleData`).
- **Frontend (`room.html`, new `treemap.js`, `race.js`, `link_nav.js`, `previews.js`, `styles.css`):**
  - Local per-player `Article | Treemap` segmented toggle in `.article-header` (persists across hops in `RACING`, resets zoom to Level 1 on each new article).
  - Pure vanilla-JS squarified treemap layout engine + strict-CSP SVG renderer (zero inline styles, zero external JS deps) that reflows cleanly on resize.
  - 2-step Spotlight Zoom with clickable **Sibling Rail** and `All Sections` / `Esc` exit.
  - Full `Page Links` parity (section click zooms section; link label click zooms & pulses tile; Hop/Suggest works identically) + `Matches` jump auto-switches back to `Article`.
  - Docked inspector bar + ~350 ms hover-intent Wikipedia 1-line description peek (reusing `previews.js` cache).
  - Tactical tile cues (`visited ↺`, `dead-end ✕`, `suggested ★`, located pulse) + full keyboard accessibility.
  - Compact `Display` popover with 2 locally persisted switches: **Color** (`Sections` / `Monochrome`) and **Scale** (`Balanced` / `Exact`).
- **Tests:** Backend unit tests for term counting + frontend/E2E verification of 2-step navigation, `Page Links` parity, and Display toggles.

## Not Doing (and Why)
- **Cross-section hub highlighter (hovering one link lights up all its occurrences across sections)** — Deferred to `docs/BACKLOG.md` to keep V1 crisp and shippable.
- **Full Settings page/drawer (custom palettes, font sliders, peek delay knobs)** — Premature complexity during a timed race; 2 high-leverage switches in a tiny popover cover the real choices.
- **Treemap in `PAGE_PICK` or `REVEAL`** — Active racing navigation is the core job; other phases already have focused views.
- **Treemap-specific `Matches` highlighting** — `Matches` is prose-oriented; clicking a match switches back to `Article` cleanly without duplicating highlight machinery.
- **Team-synced treemap view/zoom (`Follow Driver`)** — Viewers benefit most from scouting independently (e.g., Viewer in Treemap while Driver reads Article, or vice versa).
- **Subsections (>2 layers) or keyword search/filtering** — Issue #20 is strictly 2-layer matching `Page Links`, and Wiki Chase intentionally forbids search boxes during racing.
- **External visualization libraries (D3, ECharts, etc.)** — Breaks the zero-dependency, strict-CSP architecture for an algorithm cleaner in-house.
