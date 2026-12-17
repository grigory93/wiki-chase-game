# Statement of Intent: UI Clarity & Target-Word Matches

**Date:** 2026-12-16
**Status:** Confirmed via `/grill-me`

## Problem & Goals

Six player-facing UX gaps slow down or confuse players during Lobby, Page Pick, and Active Race:

1. **Stale 2-player warning for guests in Lobby:** Guests see `"Waiting for at least 2 players."` even when 2+ players are already in the room, directly above `"Waiting for the host to assign teams…"`.
2. **Stale 2-player warning for the host in Lobby:** The host also sees `"Waiting for at least 2 players."` after 2+ players join, instead of a clear signal that the room is ready to assign teams.
3. **Missing self-identity indicator:** Players waiting in the room cannot tell at a glance which nickname their browser tab represents.
4. **Missing Driver designation on Page Pick:** When picking a secret article, the Driver has no explicit badge or prompt indicating they are the Driver responsible for picking and locking in, and Viewers do not see who their Driver is.
5. **Unshared draft pick on Page Pick:** When the Driver clicks Random (or types/selects a candidate article) before locking in, teammates on the same team see nothing until the pick is locked.
6. **Target-word highlighting & Matches tab during Race:** Scanning dense Wikipedia articles for words from the Target article title is tedious. Players want automatic exact whole-word highlighting of meaningful target-title words in the current article, controlled via a dedicated `"Matches"` tab alongside `"Page Links"`.

## Confirmed Decisions

- **Lobby waiting hint (Tasks 1 & 2):**
  - Show `"Waiting for at least 2 players."` only when fewer than 2 connected players are in the lobby.
  - Once 2+ connected players are present: hide the warning for guests (keeping `"Waiting for the host to assign teams…"`), and for the host update the hint to `"Ready — assign teams when everyone's in."`.
- **Player identity (Task 3):**
  - Show a player name pill in the top-right room header next to the Room code (visible across Lobby, Team Assignment, Page Pick, Countdown, and Reveal).
  - Tag the current player's chip with `(you)` in Lobby and Team Assignment player lists.
- **Driver designation on Page Pick (Task 4):**
  - Show a `Driver` badge and concise action prompt (`"You're the Driver — pick and lock in your team's secret article."`) when the player is the team's Driver.
  - For Viewers, name their Driver (`"Waiting for <Name> (Driver) to pick and lock in."`).
- **Broadcast Driver's draft pick (Task 5):**
  - Broadcast any Driver draft selection (Random click, autocomplete selection, or debounced typing) to teammates on the same team only (never the rival team) as a read-only preview (title + Wikipedia preview card) before Lock In.
- **Target-word Matches feature (Task 6):**
  - Works in both Team Race and Solo Run.
  - Parse the Target article title by splitting on whitespace and punctuation (hyphens, parentheses, etc.) into unique lowercase words, excluding common English stop words (`the`, `of`, `in`, `a`, `an`, `and`, `to`, `for`, `on`, `at`, `by`, `with`, `from`, `as`, `is`, `or`, `be`, `this`, `that`, `it`). If filtering removes all words, fall back to keeping the parsed words.
  - Highlight exact whole-word, case-insensitive matches across all article text (both prose and inside clickable links) using a distinct subtle pastel color per word (WCAG AA compliant contrast + underline cue).
  - Add a `"Matches"` tab next to `"Page Links"` in the left race sidebar, with a total match count badge.
  - Highlights start ON by default for all parsed target words and persist per-word on/off toggles across page hops within the same match.
  - Each word row in `"Matches"` displays a color swatch, on/off toggle, match count on the current page, and Prev/Next jump buttons to scroll through occurrences in the article.

## Out of Scope

- Fuzzy/stemming/plural matching (strict exact whole-word case-insensitive only).
- Adding a free-text search box to Page Links or Matches (preserves tactical link-racing gameplay).
- Cross-team visibility of draft picks (draft picks remain strictly team-private).
