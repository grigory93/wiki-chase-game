# Confirmed Statement of Intent: Wiki Chase V2 Focused UI/UX Redesign

- **Outcome:** Transform Wiki Chase from a rough, basic prototype into an appealing, simplified, and aesthetically pleasant game—framed by a crisp high-contrast game shell around a spacious, comfortable light reading canvas across every screen.
- **User:** Players (Drivers and Teammate Viewers) in 2-Team Race and Solo Time-Trial modes who want their full attention on playing the link-chase game rather than fighting visual clutter or scanning walls of text.
- **Why now:** The V1 UI looks primitive and unattractive, wastes half the viewport on an obfuscated opponent split-screen, crowds the player with stacked toolbars, and draws trace lines straight across page titles.
- **Success:**
  1. **Appealing, aesthetically pleasant UI:** Every screen (Landing, Lobby, Page Pick, Countdown, Race, Reveal) replaces the primitive prototype look with refined typography, cohesive visual hierarchy, tactile game controls, and polished motion.
  2. **No split-screen / no opponent page:** The opponent's obfuscated page view (and its backend HTML/scroll/click-flash plumbing) is completely gone; opponent progress is shown strictly via their branching trace with hidden titles (plus non-blocking drama alerts).
  3. **Readable, non-overlapping trace:** Trace graphs draw clear directional arrows between nodes and position page names above or below nodes so arrows never cross or block node names.
  4. **Efficient, uncluttered player view with 100% functionality preserved:** Redundant bars (separate breadcrumb bar and pane toolbar) are consolidated into one compact HUD and an interactive trace (click any ancestor node or `← Back` to roll back), giving maximum screen space to the game without losing timers, stats, alerts, Driver handoff, or post-game reveal/awards.
  5. **Game-first link navigation:** Each article's eligible Wikipedia links are parsed into a left-hand, section-grouped link navigator so players can effortlessly jump/scroll-and-highlight links within the article or click to hop directly—eliminating tedious full-page scanning while keeping the game tactical (no keyword search box).
- **Constraint:** Preserve all core game rules, roles, accessibility (keyboard + WCAG 2.2 AA), strict server-side sanitization/CSP, per-tab `sessionStorage` isolation, and zero-leakage opponent privacy.
- **Out of scope:** New game mechanics (spectator mode, user accounts, power-ups, text search/filtering in the link panel, full dark-mode article prose, or post-game timeline scrubber replay).
