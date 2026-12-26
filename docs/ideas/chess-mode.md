# Team Chess Mode (Turn-Based, Chess-Clocked Play)

**Date:** 2026-12-26
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/21
**Confirmed Intent:** [chess-mode.md](../intent/chess-mode.md)

## Problem Statement
How might we turn Wiki Chase's shared Start → Target race into a tense, deliberate, chess-clocked turn-based duel for two teams—where every link hop or rollback spends real Fischer clock time and permanently claims territory across `Article`, `Page Links`, and `Treemap`—without cluttering the race workspace or breaking Wiki Chase's server-authoritative, zero-dependency architecture?

## Recommended Direction
**Clean Tactical Chess (Direction A):** Introduce **`Team Chess`** as a first-class third mode on the Landing page alongside `Team Race` and `Solo`, designed for two teams (`Driver` + `Viewers` per side, scaling naturally to 1v1). When `Team Chess` is selected, the room form replaces the general `Time Limit` dropdown with two chess-native settings: **Time Control** using Fischer clocks (`Blitz 3+3`, `Rapid 5+5` default, `Rapid 10+10`, `Classical 20+20` — named by chess convention; minutes + seconds added per completed move) and **Board Visibility** (`Fog of War` default, or `Open Board`). Matches reuse Wiki Chase's full Lobby → Team Assignment → Page Pick → Countdown → Racing → Reveal lifecycle, choosing the 1st mover randomly via CSPRNG.

During `RACING`, teams alternate single moves: either one forward link hop or a rollback (both 1-step `Back` and multi-hop **Trace** rollback count as a single move). **Scorched-Earth** blocking applies permanently to the opposing team: every intermediate canonical article a team steps onto becomes unavailable (grayed out with non-color WCAG AA cues) to the rival everywhere it appears (`Article`, `Page Links`, `Treemap`) for the remainder of the match—even after rollback—while `Start`, `Target`, and a team's own pages remain unblocked. Server-authoritative clocks tick only on the active side's turn, pause cleanly during Wikipedia article fetch/sanitization so network latency never steals time, and award the Fischer increment upon move completion. Both teams retain **full independent navigation** while waiting (browsing `Article` or `Treemap`, `Page Links`, `Matches`, Trace inspection, and Viewer suggestions), paired with a clear Turn Banner, accessible move announcements, and a `● Your turn — Wiki Chase` browser tab title cue.

To keep turn order fair while preserving first-mover initiative, if the 1st team reaches `Target` on move N, the match enters an explicit **Final Move** equalizer beat giving the 2nd team its matching move N: reaching `Target` too ends in a **Draw**, while any other move or timeout gives the 1st team the win. Reaching `Target` first as the 2nd team wins immediately, flagging (`0:00`) loses on time, and starting a turn with zero legal moves (trapped on `Start` with every outgoing link blocked) ends in a **Draw (stalemate)**—all transitioning cleanly straight to `REVEAL`.

## Key Assumptions to Validate
- [ ] **Fischer time controls (`3+3`, `5+5`, `10+10`, `20+20`) feel right for real Wikipedia reading + team talk** — Playtest a full `Blitz 3+3` and `Rapid 5+5` match across two tabs to verify clock tension and increment pacing.
- [ ] **Server clock pause during Wikipedia fetch eliminates latency unfairness without clock drift** — Verify client smooth countdown stays tightly synchronized with server remaining-ms snapshots across slow/mega-article hops.
- [ ] **Redirect-aware Scorched-Earth blocking never leaks secret titles in Fog of War** — Test clicking an uncached Wikipedia redirect that resolves to a rival-claimed canonical page: verify turn/clock are preserved, redirect is cached and immediately grayed out, and Fog notice omits the canonical title.
- [ ] **Blocked links are unmistakable across `Article`, `Page Links`, and `Treemap` without relying on color alone** — Audit WCAG 2.2 AA contrast, icon/badge/strikethrough/disabled semantics, and keyboard focus behavior across all three views.
- [ ] **Waiting-turn experience feels active rather than idle** — Verify Viewers can suggest and Drivers can switch `Article`/`Treemap`, inspect `Page Links`/`Matches`, and plan smoothly while action controls clearly communicate `"Waiting for rival's move"`.

## MVP Scope
**In scope:**
- **Room Creation & Models (`models.py`, `index.html`, `landing.js`):** Add `GameMode.TWO_TEAM_CHESS` (`two_team_chess`), `ChessTimeControl` (`blitz_3_3`, `rapid_5_5`, `rapid_10_10`, `classical_20_20`), and `chess_visibility` (`fog` default / `open`), conditionally displayed on the landing page.
- **Server Turn, Clock & Blocking Engine (`room_manager.py`, `ws_manager.py`, `main.py`):**
  - CSPRNG 1st-mover selection, alternating turn state, move counter, and server-side per-team remaining-ms clocks + async flag timer (paused during Wikipedia fetch, Fischer increment on move commit).
  - Permanent Scorched-Earth `claimed_canonical_titles` per team (`Start` & `Target` immune), opponent-only `link_states[link_id] = "blocked"` projection, and uncached-redirect bounce (no turn/clock penalty, Fog-safe message).
  - Both 1-step `Back` and multi-hop Trace rollback allowed as a single move.
  - **Final Move** equalizer state when Team 1 hits `Target` on move N (Team 2 hits `Target` → **Draw**; otherwise Team 1 wins), immediate win if Team 2 hits `Target` first, flag loss on `0:00`, and stalemate **Draw** on zero legal moves; direct transition to `REVEAL` (skipping `WINNER_DECLARED` / `FINISHED_CONTINUE`).
  - Recipient-scoped visibility: strict Fog of War when `fog` (preserving all existing security invariants); live rival Trace titles & move title announcements when `open` (keeping `PAGE_PICK` drafts and team links/notes strictly private).
- **Frontend Chess Race UI (`room.html`, `app.js`, `race.js`, `link_nav.js`, `treemap.js`, `trace.js`, `styles.css`):**
  - Dual per-team chess clocks with active-turn highlight and low-time warning state.
  - Compact Turn Banner & accessible `aria-live` move announcements + `Final Move` equalizer banner + browser tab `● Your turn` title indicator.
  - Full independent waiting-turn navigation (`Article`, `Treemap`, `Page Links`, `Matches`, Trace inspection, Viewer suggestions) with move/rollback actions gated cleanly to active team's Driver.
  - Consistent `blocked` link rendering (non-color cues + `aria-disabled` / non-navigable) across `Article`, `Page Links`, and `Treemap`.
  - `REVEAL` support for **Draw** outcomes (equalized Target finish or stalemate) and **Win on Time** outcomes alongside standard wins.
- **Tests:** Unit & WebSocket integration tests covering turn enforcement, Fischer clocks & flagging, fetch-pause fairness, Scorched-Earth blocking & redirect bounce, Fog vs. Open projection security, multi-hop rollback as 1 move, Final Move equalizer + Draw, stalemate Draw, plus JS unit tests and real-browser 2-tab verification.

## Not Doing (and Why)
- **Dedicated Move History sidebar panel** — Competes for horizontal space with the Wikipedia article / Treemap (violates *"maximize race space"*); a crisp Turn Banner + latest move announcement delivers the rhythm without chrome bloat.
- **Fog "Footprint Echo" pop-up alerts** — Blurs the clean distinction between `Fog of War` and `Open Board` now that visibility is an explicit room toggle.
- **Rollback-unlocks blocking** — Permanent Scorched-Earth claims reward earned territory and avoid confusing "why did that link re-enable?" state changes.
- **Voluntary draw offers, resign buttons, premoves, audio chimes, ELO/ratings, AI opponents, or Solo chess** — Explicitly out of scope for V1 to keep the core loop lean and shippable.
- **Rematch first-mover swap / multi-game match series** — Random CSPRNG coin flip per match is sufficient for V1.
- **Whole-game automatic/highlighted final-hop assist** — Affects all modes; parked separately in `docs/BACKLOG.md` (#12).

## Open Questions
*All resolved in spec review — see [SPEC.md §13](../spec/011-chess-mode/SPEC.md).*

1. **Default Time Control on Landing:** Resolved — `Rapid 5+5`.
2. **Open Board UI surface:** In `Open Board` mode, in addition to unblurring the rival's Trace nodes and showing the destination title in the Turn Banner, should the rival's current article title also appear inline in the top Rival Telemetry summary?
3. **Late joiners & Driver disconnect:** Confirm existing behavior applies unchanged (late joiners balance teams as Viewer/Driver; if the active Driver disconnects, a connected teammate auto-promotes to Driver while the clock keeps running; if a team has 0 connected players, the clock continues until reconnect or flag).
