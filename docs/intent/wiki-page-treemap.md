# Statement of Intent: Wiki Page Treemap View

**Date:** 2026-12-25
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/20
**Status:** Confirmed via `interview-me`

## Problem & Goals

Reading long Wikipedia prose or scrolling flat link lists during a live Wiki Chase race makes it hard to grasp which concepts dominate an article and where its richest outgoing bridges live. Players want a 2-layer hierarchical **Treemap** view of the current Wikipedia article as an active, playable alternative to reading the article text during a race.

## Confirmed Statement of Intent

- **Outcome:** Add a 2-layer hierarchical **Treemap** view (`Article` ↔ `Treemap` toggle) to the active `RACING` pane as an active, playable alternative to reading the Wikipedia article, where top-layer rectangles are the exact `Page Links` sections (`Overview`, `Quick Facts`, body `<h2>` sections) and bottom-layer rectangles are their links sized by whole-page term occurrence count.
- **User:** Both **Drivers** and **Viewers** in Solo and 2-Team matches, each toggling locally per player (defaulting to `Article`, persisting across hops).
- **Why now:** Give players a fast, visual "concept radar" to spot dominant topics and navigate dense Wikipedia pages without reading long prose or scrolling flat link lists.
- **Success:** Players can race end-to-end in Treemap view using a safe **2-step flow** (Level 1 full-page overview → click a section to zoom into Level 2 → click a link tile to hop as Driver or suggest as Viewer, with hover/focus tooltips for small tiles), with `Page Links` working identically to Article view (section jump zooms that section, link locate zooms & highlights that tile without hopping, Hop/Suggest buttons work as usual) and tiles showing `visited`, `dead-end`, and `suggested` cues.
- **Constraint:** Each link tile's weight is the whole-page, case-insensitive whole-word occurrence count across the sanitized article text (linked + unlinked mentions, minimum 1), matching the canonical target title with label fallback/max so cross-section duplicates share the same weight; top-layer section size is the sum of its link weights. Must stay fast on mega-articles and fit the existing zero-dependency, strict-CSP architecture.
- **Out of Scope:** Treemap in `PAGE_PICK` or `REVEAL`, treemap-specific `Matches` highlighting (clicking a `Matches` result switches back to `Article`), team-synced treemap zoom/view state, >2 hierarchy levels (subsections), or keyword search/filtering (preserving Wiki Chase's no-search rule).
