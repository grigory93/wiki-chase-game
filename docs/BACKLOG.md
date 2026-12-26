# Backlog, Notes & Future Improvements

This document tracks known edge cases, open product decisions, technical notes, and deferred ideas for future spec iterations (`docs/spec/002-...` and beyond). Shipped iteration folders under `docs/spec/` remain immutable; promote items from here into a new iteration folder when ready to build them.

---

## Product Decisions & Known Edge Cases

### 1. Host Disconnect Grace Period (`001-v1-core-game` §2.2 vs §7.5)
- **Current behavior:** If the Host's WebSocket disconnects at any phase (`LOBBY` through `REVEAL`), the server immediately transitions the room to `ENDED` (`"Host disconnected. Game over."`) and notifies all remaining players.
- **Problem / friction:** Even an accidental browser refresh or a 2-second Wi-Fi drop by the Host immediately ends the match for everyone, whereas non-Host players recover seamlessly on reconnect.
- **Candidate improvements:**
  - Add a short reconnect grace period (e.g., 10–15 seconds) before terminating the room, showing a `"Host reconnecting…"` banner in the meantime; or
  - Transfer Host privileges to the next connected player instead of terminating the room.

### 2. Identical Canonical Picks by Both Teams (`001-v1-core-game` §3.3)
- **Current behavior:** No special handling; if both teams independently select the exact same canonical article, players restart the match.
- **Candidate improvement:** Detect identical canonical picks on lock-in and ask one or both Drivers to pick again (or auto-swap one pick with a random eligible article).

### 3. Mid-Race Forfeit / End Match Control (`001-v1-core-game` §1)
- **Current behavior:** No surrender or early-end button during `RACING` (unlimited-time matches have no early exit, relying only on an optional pre-configured match time limit).
- **Candidate improvement:** Add a lightweight mid-race **Forfeit / End & Reveal** escape hatch (mutual forfeit or Host-initiated jump to `REVEAL`) when a match stalls on a difficult target.

### 4. Manual 1-Click Player Team Swaps in Lobby (`001-v1-core-game` §3.2)
- **Current behavior:** During `TEAM_ASSIGNMENT`, the Host can only assign teams randomly or click `Reshuffle Teams` randomly—there is no way to move a specific player between Team A and Team B (or let players choose/switch sides).
- **Candidate improvement:** Allow 1-click manual player swaps between Team A and Team B (and/or Driver selection) during `TEAM_ASSIGNMENT` alongside random assignment.

---

## Deferred Feature Ideas

### 5. Interactive Post-Game Timeline Replay
- V1 provides static side-by-side unblurred trace trees with per-node timestamps.
- Future iteration: add a timeline scrubber / playback bar that replays both teams' clicks, rollbacks, and alerts chronologically.

### 6. Generative AI Gameplay Features
- Intentionally omitted from V1.
- Revisit only if a clear gameplay value-add emerges (for example, humorous post-match sports-style commentary summarizing the dead-end detours, or themed daily Start/Target pair curation).

### 7. Multi-Instance Scaling & Persistence
- V1 keeps all room state in process memory and deploys to Cloud Run with `--max-instances=1` (zero external database).
- Future iteration (only if concurrent load outgrows a single instance): move room state and pub/sub fan-out to Redis / Memorystore, and optionally add persistent match history or leaderboards.

### 8. Adversarial Elements in the Game
- Optional Host Room toggle for 2-Team Race (pure Wikipedia graph/info rules, no arcade/UI disruptions; effects remain hidden until a Driver attempts to hop with a free bounce and silent release on rollback; `Start` and `Target` are always immune).
- **Active-Path Page Claim (MVP):** Intermediate articles on a team's active path are blocked for the opposing team and silently unblock on rollback (or match finish), with a directed-edge (`A → B`) variant as a lighter fallback.
- **Picked-Clean Hub Wake:** Articles a team has already passed through remain enterable for the trailing team, with their `Quick Facts` infobox shortcuts disabled.
- **Secret Pre-Race Bridge Veto:** Short beat after `Start → Target` reveal where each Driver secretly bans one predicted intermediate article for the rival.
- **Movable Seal Pin:** One active outgoing-link seal token per team to block a chosen link without visiting it; moving the pin silently unseals the previous link.


### 9. Attack / Counter-attack Game Mode
Introduce an option for new mode of the game: each team still picks a wiki page, but then they race in opposite directions - each team races from the site it picked to the other team's site.

When we create a Game Room we pick 2-Team Play with such option enabled (disabled by default).

### 10. Race to the Middle
Instead of each team racing from the same page to a target, make the teams race from different starting pages. As before, each team picks a page and that page will be either a starting page for the opposite team or a target - the selection is based on chance. The 3d page is randomly chosen by the game itself. Now, that I formulated the rules I think they introduce some assymetric side-effects that may disadvantage one team against another: thus this logic should be re-visited and refined.

### 11. Treemap Cross-Section Hub Highlighter (Follow-up to Issue #20)
- **Idea:** In the Level 1 full-page Treemap overview, hovering or focusing a link tile (or hovering a row in `Page Links`) simultaneously highlights **all sibling instances of that same canonical link across every section** where it appears, turning cross-section duplication into an instant visual signal for article-wide hub concepts.
- **Also candidate follow-ups:** Bi-directional hover sync between Treemap tiles and `Page Links` rows; optional visual badge for links appearing in 3+ sections.
- **Why deferred:** Deferred from Treemap V1 (`010-wiki-page-treemap`) to keep the first shipping slice focused on 2-step Spotlight Zoom, `Page Links` parity, and Hover-Intent Concept Peek.

### 12. Target-Link Auto-Highlight / Final-Hop Assist (All Modes)
- **Idea:** When a team lands on an article that directly links to the `Target` article (i.e. `match_point`), reduce tedious link-hunting by automatically scrolling to and highlighting the target link (or surfacing a jump cue) instead of forcing manual scanning.
- **Design caution:** Avoid **automatic final-hop clicking**, which would break turn parity in Chess mode (turning 1 move into 2 hops), auto-end matches if `Start` links to `Target`, skip `match_point` drama, and cause confusing accidental wins on piped/redirect links. Even auto-highlighting trades off the endgame "spot the link under pressure" sprint and `Matches` tab payoff, so decide whether it should be a room option or subtle cue.
- **Why deferred:** Applies across all game modes (Solo, 2-Team Race, Chess) and kept out of Chess Mode V1 (`#21`) to maintain scope discipline.

---

## Shipped / Promoted to Specs

The following former backlog items were promoted and shipped in [`005-group-play-polish`](./spec/005-group-play-polish/SPEC.md):
- **Late joins (balanced 2-Team assignment):** Newcomers joining any active 2-Team phase (`TEAM_ASSIGNMENT` through `REVEAL`) are assigned to the team with fewer connected players (CSPRNG tie-break), join as Viewer (or Driver if that team has no connected Driver), receive live state + article sync, and trigger a subtle room-wide join toast.
- **Team Rename, Optional Meeting Link & Notes:** Host-only on `TEAM_ASSIGNMENT` via team rename inputs plus collapsed-by-default optional `http(s)` meeting URL and short team notes; recipient-scoped privacy ensures teams only see their own link/notes read-only in `PAGE_PICK` and `RACING` (zero UI when blank).
- **Game Over Effects:** Minimal Reveal-screen-only animated trophy/banner pulse and single-shot CSP-safe CSS confetti burst on wins (zero audio, respects `prefers-reduced-motion`).
- **Trace Page View Improvements:** Instant hover/focus Node Inspector with full untruncated page titles, hop number, timestamps, and dwell duration; horizontal scroll fade hints; opponent trace reveal on finish and Reveal; crossed-article highlights; linked Reveal SVG↔list hover; and clickable Reveal Wikipedia nodes. *(Static pop-up Trace window intentionally skipped per product decision.)*

---

## Technical & Operational Notes

### 8. Mega-Article Sanitization Latency
- V1 optimized `sanitize_article_html` by 2.24× (`746 ms → 333 ms` p50 on `United States`, 1.5 MB raw HTML) and relies on `uvicorn`'s default WebSocket `per-message-deflate` compression (~250 KB → ~45 KB on the wire).
- If synchronous HTML parsing on very large articles ever blocks the asyncio event loop under high concurrency, offload `sanitize_article_html` + `redact_article_for_opponent` via `asyncio.to_thread(...)`.

### 9. Deduplicate CI Runs on `feat/*` PRs (`.github/workflows/ci.yml`)
- **Current behavior:** `ci.yml` triggers on both `pull_request: branches: [main]` and `push: branches: [main, "feat/**"]`, causing every push to an open `feat/*` PR to run two pairs of checks (`(push)` + `(pull_request)` for both `lint-and-test` and `docker-build`).
- **Candidate improvement:** Trim `push.branches` to `[main]` so PRs run once via `pull_request` consistently across all branch prefixes (`feat/`, `fix/`, `chore/`, `docs/`), and optionally add a `concurrency` group (`cancel-in-progress: true` on non-`main` refs) to cancel superseded runs on rapid pushes.
