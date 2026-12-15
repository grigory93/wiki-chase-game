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
- **Current behavior:** No surrender or early-end button during `RACING` (each team tracks elapsed time with its own timer, or relies on an optional configured match time limit).
- **Candidate improvement:** Allow a mutual forfeit or Host-initiated jump to `REVEAL` if a match stalls on a difficult target.

---

## Deferred Feature Ideas

### 4. Interactive Post-Game Timeline Replay
- V1 provides static side-by-side unblurred trace trees with per-node timestamps.
- Future iteration: add a timeline scrubber / playback bar that replays both teams' clicks, rollbacks, and alerts chronologically.

### 5. Generative AI Gameplay Features
- Intentionally omitted from V1.
- Revisit only if a clear gameplay value-add emerges (for example, humorous post-match sports-style commentary summarizing the dead-end detours, or themed daily Start/Target pair curation).

### 6. Multi-Instance Scaling & Persistence
- V1 keeps all room state in process memory and deploys to Cloud Run with `--max-instances=1` (zero external database).
- Future iteration (only if concurrent load outgrows a single instance): move room state and pub/sub fan-out to Redis / Memorystore, and optionally add persistent match history or leaderboards.

---

## Shipped / Promoted to Specs

The following former backlog items were promoted and shipped in [`005-group-play-polish`](./spec/005-group-play-polish/SPEC.md):
- **Late joins (balanced 2-Team assignment):** Newcomers joining any active 2-Team phase (`TEAM_ASSIGNMENT` through `REVEAL`) are assigned to the team with fewer connected players (CSPRNG tie-break), join as Viewer (or Driver if that team has no connected Driver), receive live state + article sync, and trigger a subtle room-wide join toast.
- **Team Rename, Optional Meeting Link & Notes:** Host-only on `TEAM_ASSIGNMENT` via team rename inputs plus collapsed-by-default optional `http(s)` meeting URL and short team notes; recipient-scoped privacy ensures teams only see their own link/notes read-only in `PAGE_PICK` and `RACING` (zero UI when blank).
- **Game Over Effects:** Minimal Reveal-screen-only animated trophy/banner pulse and single-shot CSP-safe CSS confetti burst on wins (zero audio, respects `prefers-reduced-motion`).
- **Trace Page View Improvements:** Instant hover/focus Node Inspector with full untruncated page titles, hop number, timestamps, and dwell duration; horizontal scroll fade hints; opponent trace reveal on finish and Reveal; crossed-article highlights; linked Reveal SVG↔list hover; and clickable Reveal Wikipedia nodes. *(Static pop-up Trace window intentionally skipped per product decision.)*

---

## Technical & Operational Notes

### 7. Mega-Article Sanitization Latency
- V1 optimized `sanitize_article_html` by 2.24× (`746 ms → 333 ms` p50 on `United States`, 1.5 MB raw HTML) and relies on `uvicorn`'s default WebSocket `per-message-deflate` compression (~250 KB → ~45 KB on the wire).
- If synchronous HTML parsing on very large articles ever blocks the asyncio event loop under high concurrency, offload `sanitize_article_html` + `redact_article_for_opponent` via `asyncio.to_thread(...)`.
