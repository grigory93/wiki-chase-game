# Wiki Chase (2 Teams Game) — V1 Specification

**Iteration:** `001-v1-core-game`  
**Version:** Draft v1.1  
**Target Deployment Platform:** Google Cloud Platform (GCP), plus local execution for development and two-window testing

---

## 1. Problem Statement & Goals

**Wiki Chase** is a real-time, head-to-head Wikipedia racing game for two teams, with a Solo Time-Trial mode for single-player play. Players start on an English Wikipedia article and race to reach a Target English Wikipedia article using only internal blue article links.

### V1 Goals
1. **Parallel Split-Screen Competition:** In a 2-team match, each team plays on its own browser window split into two halves: an interactive view of their own team's current Wikipedia page on the left, and a live read-only view of the opposing team's current page on the right.
2. **Meaningful Partial Visibility (Opponent Obfuscation):** Keep the opponent's half engaging to watch without enabling route copying. The opponent's article titles, links, and images are redacted before reaching the viewer's browser, while surrounding article prose, live scrolling, click flashes, drama alerts, progress metrics, and an unnamed branching path minimap remain visible.
3. **Complete Branching Trace History:** Strictly enforce a single active path per team at all times while preserving every rollback and abandoned dead-end branch in a visible trace tree for both live tracking and post-game review.
4. **Zero-Friction, Ephemeral Sessions:** Require no user accounts, login, or database. Players join a room with a nickname, get randomly divided into two teams, and play immediately—both locally (using two windows of the same browser) and when deployed on Google Cloud Platform (GCP).

### Out of Scope for V1
- **Spectator Mode:** No spectator role, spectator links, or TV/projector view.
- **Persistent Storage & User Accounts:** No login, player profiles, leaderboards, or saved match history. All active room state is ephemeral; restarting the server clears active rooms.
- **Multi-Language Wikipedia:** English Wikipedia (`en.wikipedia.org`) only.
- **Give-Up / Forfeit Mechanics:** No surrender or force-end button during a race (each team tracks elapsed time via its own timer).
- **Power-Ups, Sabotage & Reaction Emotes:** Pure link-navigation competition only.
- **Configurable Obfuscation Presets:** V1 ships only the single defined obfuscation rule.

### Deferred to Future Iterations
- **Interactive Post-Game Timeline Replay:** A scrubber/playback bar replaying moves chronologically (V1 provides static side-by-side unblurred trace trees with per-node timestamps).
- **Generative AI Features:** Not planned for V1; may be revisited in a future iteration if a compelling gameplay use case emerges.

---

## 2. Roles & Modes

### 2.1 Game Modes
1. **2-Team Race (Primary):** Two teams (Team A and Team B) race simultaneously from the same Starting article to the same Target article. Requires at least 2 players in the room to start.
2. **Solo Time-Trial:** A single player races the clock from a Starting article to a Target article using the same link rules, rollback tree, and post-game trace summary.

### 2.2 Participant Roles (2-Team Race)
- **Host:** The player who created the room. Participates on whichever team they are assigned to, controls lobby transitions (team assignment, optional reshuffle, starting setup, and Play Again). If the Host disconnects, the match ends immediately for all participants.
- **Driver (1 per team):** The single team member authorized to pick the team's initial page, click links, roll back, and make the post-win Continue/Reveal decision when their team is the runner-up.
- **Teammate Viewer (0 or more per team):** Other members assigned to the same team. They see their team's interactive pane in read-only mode (live-synced to the Driver's current page and scroll position) alongside the opponent's obfuscated pane.
  - **Driver Handoff:** The active Driver may explicitly hand off Driver control to any connected Teammate Viewer on their team. Teammate Viewers cannot seize control unilaterally.
  - **Automatic Driver Failover:** If a team's active Driver disconnects (and is not the Host), Driver control automatically transfers to the next connected teammate on that team in join order. If no connected teammates remain on that team, the team remains paused until a member reconnects or the match ends.

---

## 3. Match Lifecycle & State Machine

### 3.1 2-Team Race State Machine

```mermaid
stateDiagram-v2
    [*] --> LOBBY: Host creates room
    LOBBY --> TEAM_ASSIGNMENT: Host clicks "Assign Teams" (min 2 players)
    TEAM_ASSIGNMENT --> TEAM_ASSIGNMENT: Host clicks "Reshuffle Teams"
    TEAM_ASSIGNMENT --> PAGE_PICK: Host confirms teams
    PAGE_PICK --> COUNTDOWN: Both Drivers lock picks & coin flip assigns Start/Target
    COUNTDOWN --> RACING: 3-2-1-GO countdown finishes
    RACING --> WINNER_DECLARED: First team reaches Target (or match time limit expires)
    WINNER_DECLARED --> FINISHED_CONTINUE: Runner-up Driver chooses "Keep Playing"
    WINNER_DECLARED --> REVEAL: Runner-up Driver chooses "View Full Reveal" (or time limit expired)
    FINISHED_CONTINUE --> REVEAL: Runner-up reaches Target, chooses "View Full Reveal", or time limit expires
    REVEAL --> LOBBY: Host clicks "Play Again"
    LOBBY --> ENDED: Host disconnects
    TEAM_ASSIGNMENT --> ENDED: Host disconnects
    PAGE_PICK --> ENDED: Host disconnects
    COUNTDOWN --> ENDED: Host disconnects
    RACING --> ENDED: Host disconnects
    WINNER_DECLARED --> ENDED: Host disconnects
    FINISHED_CONTINUE --> ENDED: Host disconnects
    REVEAL --> ENDED: Host disconnects
```

### 3.2 Solo Time-Trial Lifecycle
- `PAGE_PICK` → `COUNTDOWN` → `RACING` → `REVEAL` (and optionally back to `PAGE_PICK` on "Play Again").
- Skips Lobby team splitting and the 2-team coin flip; the player directly selects or randomizes a Starting article and a distinct Target article.

### 3.3 Phase-by-Phase Functional Requirements

#### Phase 1: Lobby (`LOBBY`) & Team Assignment (`TEAM_ASSIGNMENT`)
- **Room Creation:** Any visitor may create a room by selecting a mode (`2-Team Race` or `Solo Time-Trial`), entering a nickname, and optionally configuring a match time limit (default: `Unlimited`; optional fixed durations such as `5 min`, `10 min`, `15 min`).
- **Room Joining:** A room has a short human-readable join code and shareable join link. Players join by entering a nickname unique within the room.
- **No Late Joining:** New players may join only while the room is in `LOBBY`. Any join attempt once the room enters `TEAM_ASSIGNMENT` or any later state must be rejected with a clear message.
- **Random Team Split:** When the Host triggers team assignment (requiring at least 2 connected players), the server randomly partitions all joined players as evenly as possible between Team A and Team B (difference of at most 1 player when the player count is odd). For 2 players, 1 is assigned to Team A and 1 to Team B.
- **Initial Driver & Reshuffle:** The first player assigned to each team becomes its initial Driver. While in `TEAM_ASSIGNMENT`, the Host may reshuffle teams before confirming and advancing to `PAGE_PICK`.

#### Phase 2: Secret Page Pick & Coin Flip (`PAGE_PICK` → `COUNTDOWN`)
- Each team's Driver secretly selects **1 English Wikipedia article** (visible to their own teammates, hidden from the opposing team):
  - **Search Autocomplete:** Players can search English Wikipedia articles by title.
  - **Random Article:** Players can request a random eligible article.
- **Unified Article Eligibility Rules:** Both manually selected and randomly drawn articles must satisfy the same criteria:
  - Resolves to an existing canonical article in the English Wikipedia main article namespace.
  - Is not a disambiguation page.
  - Has sufficient outgoing internal article links (minimum threshold, e.g., at least 10 eligible body links) so it is playable if chosen as Start.
  - Has incoming internal article links from other Wikipedia articles (minimum threshold, e.g., at least 10 incoming links) so it is reachable if chosen as Target.
- **No Duplicate-Pick Special Handling:** If both teams independently happen to select the same canonical article, no special conflict-resolution flow is required in V1; players simply restart the match.
- **Coin Flip & Countdown:** Once both Drivers lock in their selections, the server randomly assigns one article as the **Starting Page** and the other as the **Target Page** (50/50 probability). Both teams see the revealed Starting Page and Target Page during a brief synchronized `3, 2, 1, GO!` countdown before `RACING` begins.

#### Phase 3: Parallel Race (`RACING`)
- Both teams begin on the canonical Starting Page simultaneously, and both per-team elapsed timers start at `00:00`.
- Each team's Driver navigates by clicking eligible blue internal links on their left pane or rolling back along their active path.
- **Server-Authoritative Single-Path Integrity:**
  - Each team has strictly one active position (one active path) at all times.
  - A navigation move is valid only if it references an eligible link present on the team's current active article and originates from that team's active Driver.
  - Clients must not be able to specify an arbitrary destination article to jump to; the server determines the destination solely from the link selected on the current active article.
  - Any request from a stale page, duplicate tab, or non-Driver must be rejected without mutating game state, and the client resynchronizes to the team's authoritative active page.
- **Redirect Handling:** If a clicked link points to a Wikipedia redirect, the server resolves it to its canonical article. Landing on any redirect to the Target article immediately counts as reaching the Target.
- **Wikipedia Fetch Errors:** If retrieving an article from Wikipedia fails mid-race, the move must not advance, the team remains on its current active article, move/hop counters do not increment, and the user is shown a clear retryable error message.

#### Phase 4: Win Condition & Runner-Up Choice (`WINNER_DECLARED` → `FINISHED_CONTINUE` / `REVEAL`)
- **Immediate Winner:** The first team whose navigation resolves to the canonical Target article wins immediately. If both teams arrive simultaneously, the first move processed by the server wins.
- **Per-Team Timers:**
  - Each team displays an independent elapsed timer so teams can track their own run time.
  - The winning team's timer stops immediately upon reaching the Target.
  - The runner-up's timer continues running if they choose to keep playing, and stops when they reach the Target, choose Reveal, or a configured time limit expires.
- **Runner-Up Decision (`WINNER_DECLARED`):** Immediately upon a win, all players see a banner announcing the winner (elapsed time, active hops, total moves). The runner-up's Driver is presented with two options:
  1. **Keep Playing to Finish:** Transitions to `FINISHED_CONTINUE`. The runner-up continues racing toward the Target while both sides remain obfuscated (neither team's full trace is revealed yet, preventing spoilers for the runner-up).
  2. **End & View Full Reveal:** Transitions immediately to `REVEAL`.
- **Match Time Limit (if configured):** If an optional time limit expires during `RACING`, `WINNER_DECLARED`, or `FINISHED_CONTINUE`, the match immediately transitions to `REVEAL` displaying each team's current unfinished (or finished) path.

#### Phase 5: Unblurred Reveal & Awards (`REVEAL`)
- Both teams' full branching trace trees are unblurred and displayed side-by-side:
  - The winning or final active path is visually highlighted.
  - Every abandoned dead-end branch is preserved and displayed with full article titles and per-node timestamps.
  - Every article node links to its canonical English Wikipedia page for reference and attribution.
- **Deterministic Post-Game Awards (V1):**
  1. **Winner:** The first team to reach the Target article (awarded only if at least one team reached the Target).
  2. **Biggest Rabbit Hole:** The team with the single longest abandoned dead-end branch, measured as the maximum depth (number of nodes) from a branch point to a dead-end leaf (ties noted as shared; omitted if neither team rolled back).
  3. **Most Detours:** The team with the highest total count of rollback actions (ties noted as shared; omitted if neither team rolled back).
- **Play Again:** The Host may return all connected players in the room to `LOBBY` for a new round without requiring them to rejoin.

#### Host Disconnect (`ENDED`)
- If the Host disconnects at any phase, the match terminates immediately, all remaining participants are notified that the host disconnected and the game is over, and the room is closed.

---

## 4. Split-Screen Experience, Obfuscation & Alerts

### 4.1 Team Split-Screen Layout
Each team member sees:
- **Top HUD:**
  - Starting Page → Target Page indicator (always visible).
  - Independent elapsed timer for Team A and Team B (plus remaining time if a match time limit is configured).
  - Live counters per team: **Active Hops**, **Total Moves**, and **Rollbacks**.
  - Active Driver indicator and (for the active Driver) a control to hand off Driver status to a connected teammate.
  - **Live Dual-Trace Minimap:** Compact branching graph of both teams' paths—own team's nodes labeled with article titles (dead-end branches visually dimmed), opponent's nodes shown without titles (`?`) with dead-end branches clearly visible.
- **Left Pane (~50% width) — Own Team View:**
  - `← Back` button (1-step rollback) and clickable **Active Path Breadcrumb** (click any ancestor on the current active path to roll back directly to it).
  - Clean sanitized view of the current Wikipedia article with clickable eligible blue links.
  - Read-only indicator for Teammate Viewers (synchronized with the Driver's page and approximate scroll position).
  - Source attribution link to the live English Wikipedia article.
- **Right Pane (~50% width) — Opponent Live View (Obfuscated):**
  - Live read-only mirror of the opposing team's current page, redacted according to §4.2.
  - Live approximate scroll mirroring so teams can watch the opponent scanning the page.
  - Brief highlight flash on the specific redacted link bar when the opponent clicks a link.
  - Non-blocking live drama alert notifications (§4.3).

### 4.2 Opponent Obfuscation Contract ("Redacted Prose")
All redaction must be enforced **before content is sent to the opposing team's browser**, so inspecting page markup or network payloads cannot expose opponent article titles, link destinations, or image identities.

**Must be redacted / withheld on the opponent pane:**
1. **Main article title** — replaced with a blurred/redacted bar of approximate visual length.
2. **Infobox title and headers** — replaced with blurred/redacted bars.
3. **Bolded article subject/title in the lead paragraph** — redacted so the opening sentence does not immediately name the article.
4. **Every internal blue link** (in article body and infobox) — replaced with an inline blurred/redacted bar preserving approximate character width, with link destination and link text completely stripped.
5. **Images (UX decision: neutral blurred placeholder boxes)** — all images are replaced with neutral blurred placeholder boxes sized to the approximate image area, with **image URLs, file names, alt text, and image captions completely withheld/redacted**.
   - *Rationale:* Using neutral placeholder boxes instead of removing images preserves page vertical rhythm and makes live scroll mirroring between the two panes substantially more accurate and readable, while leaking zero visual or textual clues.
6. **Source Wikipedia article link** — withheld on the opponent pane during play (shown only after `REVEAL`).

**Remains visible on the opponent pane:**
- Non-link article prose and paragraph layout (intentionally readable as part of the live detective experience).
- Live approximate scroll position.
- Animated click flash on the specific redacted link bar clicked just before transitioning to the next page.
- Elapsed timer, active hops, total moves, rollback count, drama alerts, and unnamed branching trace minimap.

### 4.3 Live Drama Alerts (Deterministic)
All alerts are evaluated authoritatively by the server:

| Alert | Trigger Condition | Recipients | Anti-Misfire & Integrity Rules |
| :--- | :--- | :--- | :--- |
| **`Move!`** | A team navigates forward to a new article. | Opposing team | Paired with a brief flash on the clicked redacted link bar on the opponent pane. |
| **`Rollback!`** | A team rolls back 1 step or jumps back to an ancestor. | Opposing team | Displays the number of steps rolled back (`Rolled back N step(s)`). |
| **`Paths Crossed!`** | A team lands on a canonical article that the opposing team is currently on or has previously visited during the match. | Both teams | **Excludes the Starting Page.** Fires **at most once per canonical article per match** to prevent repetitive noise on hub pages or repeated returns. |
| **`Match Point!`** | A team lands on an article whose eligible outgoing links directly reach the canonical Target article (including via Wikipedia redirects). | **Opposing team only** | Never shown to the team currently on Match Point (prevents acting as a search hint). Fires once per entry onto a qualifying article and informs the opposing team that the opponent is 1 click away. |

---

## 5. Wikipedia Content Rules & Attribution

### 5.1 Eligible vs. Excluded Links
- **Eligible (clickable):** Internal blue links targeting existing articles in the English Wikipedia main article namespace (`ns=0`) located within the **main article body** (lead, body paragraphs, lists, tables, "See also") and the **infobox**.
- **Excluded (stripped or rendered as plain non-clickable text):**
  - Wikipedia site navigation chrome (top navbar, search box, left sidebar, footer, language switcher, edit/section-edit links).
  - Bottom **Categories** bar and **Navboxes** (navigation templates/boxes).
  - **References**, **Notes**, **Footnotes**, **Further Reading**, and **External Links** sections, as well as inline footnote superscript links.
  - Red links (non-existent articles).
  - Non-article namespaces (e.g., `File:`, `Help:`, `Wikipedia:`, `Special:`, `Talk:`, `Portal:`, `Template:`, `Category:`, `Module:`).
  - External URLs.
- **Normal Browser Reading:** Standard reading and scrolling inside the browser are permitted; no fragile keyboard-shortcut blocking is required in V1.

### 5.2 Attribution & Licensing (Required)
Because Wikipedia content is licensed under **Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0)**:
- The application must display a clear license and attribution notice crediting **Wikipedia and its contributors (CC BY-SA 4.0)** with a link to the license.
- Every unredacted article view (own team's active pane during play, and all articles in the post-game Reveal) must include a visible link to the corresponding source article on `en.wikipedia.org`.
- Outgoing requests to Wikipedia must comply with Wikimedia API etiquette (including a valid, non-placeholder descriptive User-Agent with contact information).

---

## 6. Trace Tree & Rollback Rules

### 6.1 Conceptual Trace Model
Each team's match history consists of:
- A **rooted branching tree** starting at the Starting Page (depth `0`), where each visit creates a node recording: canonical article title, display title, parent node, active-path depth, status (`active`, `ancestor`, `dead_end`, or `target`), entry timestamp, and exit timestamp.
- A **chronological move history** recording each forward move, rollback (with steps rolled back), and win event with timestamps relative to race start.

### 6.2 Navigation & Rollback Rules
- **Forward Move:** Creates a new child node under the team's current active node; the previous active node becomes `ancestor`, and the new node becomes `active` (or `target` if it resolves to the canonical Target article). Increments `total_moves`.
- **1-Step Back:** Moves the team's active position to the parent of the current active node. Marks the abandoned current node as `dead_end`. Increments `total_moves` and `rollback_count`. Disabled when already at the Starting Page.
- **Direct Ancestor Rollback:** Clicking any strict ancestor along the team's current active path (`Start → ... → Ancestor → ... → Current`) moves the team's active position directly to `Ancestor` in a single rollback action. Every node strictly below `Ancestor` on that abandoned active path (up to and including `Current`) is marked `dead_end`. Increments `total_moves` by 1 and `rollback_count` by 1, recording `steps_rolled_back = depth(Current) - depth(Ancestor)`.
- **Dead-End Preservation:** Abandoned branches remain permanently in the trace tree so they are visible in both the live minimap and the unblurred post-game reveal. Teams cannot directly jump back into a previously abandoned `dead_end` node (though they may navigate to the same Wikipedia article again via a normal forward link, creating a new child node).

### 6.3 Tracked Metrics (Per Team)
- **Elapsed Time:** Time since race start (stops when that team reaches Target or the match ends).
- **Active Hops:** Depth of the current active node from Start (`0` at Start).
- **Total Moves:** Cumulative count of forward moves plus rollback actions.
- **Rollbacks:** Total number of rollback actions (1-step Back or direct ancestor jumps).
- **Dead-End Nodes:** Total count of nodes marked `dead_end`.

---

## 7. Non-Functional & Operational Requirements

1. **Local Two-Window Testing (Simplicity First):** Two separate windows (or tabs) opened in the **same browser** on the same local machine must operate as two independent players in the same room without sharing or colliding on player identity.
2. **Real-Time Responsiveness:** Opponent navigation updates, rollback alerts, click flashes, and drama alerts should appear on the opposing team's screen promptly (target: under 1 second under normal network conditions).
3. **Viewport & Browser Support:** Designed for desktop browsers (minimum recommended viewport width `1024px` for comfortable split-screen play) across current versions of Chrome, Firefox, Safari, and Edge. Mobile phone layouts are out of scope for V1.
4. **Accessibility Baseline:** Status indicators (active path vs. dead-end branches, alerts, active Driver state) must not rely solely on color; use clear icons, labels, and readable text contrast.
5. **Cloud Deployment (GCP) & Accepted Ephemeral Constraints:**
   - Must be deployable to **Google Cloud Platform (GCP)** with zero external database dependencies for V1.
   - Because active rooms are held in memory with no database, it is an accepted V1 constraint that server restarts or redeployments clear active rooms, and concurrent capacity is bounded by a single running application instance.
   - Inactive rooms and cached article data must be bounded/cleaned up so memory usage stays stable over time.
   - If a player's network connection briefly drops (e.g., long-lived connection refresh), reconnecting must seamlessly restore the player's current room and team state.

---

## 8. Acceptance Criteria (V1 Definition of Done)

1. **Lobby, Late-Join Block & Random Split**
   - *Given* a Host creates a 2-Team Race room and 3 additional players join by nickname, *when* the Host assigns teams, *then* players are randomly split 2 vs. 2 with 1 Driver per team, the Host can reshuffle before confirming, and any 5th player attempting to join after `LOBBY` is rejected.
2. **Local Two-Window Independence**
   - *Given* the app is running locally and two windows are opened in the same browser, *when* Window 1 creates a room as Alice and Window 2 joins as Bob, *then* both appear as distinct players, are assigned to opposing teams, and play simultaneously without session collision.
3. **Secret Page Pick, Eligibility & Coin Flip**
   - *Given* both teams are in `PAGE_PICK`, *when* each Driver selects an eligible article (manually or via Random), *then* neither team sees the other's pick until both lock in, ineligible articles (non-existent, disambiguation, missing incoming/outgoing links) are rejected, and a 50/50 coin flip assigns Start and Target followed by a synchronized countdown.
4. **Server-Authoritative Single-Path Navigation**
   - *Given* Team A is on article X, *when* a non-Driver clicks a link, a Driver clicks a link from an outdated tab/page, or a tampered client attempts to navigate to an article not linked from X, *then* the server rejects the request, Team A stays on X, and the client resynchronizes.
5. **Opponent Obfuscation Integrity**
   - *Given* Team A is racing against Team B, *when* Team B navigates to an article containing a title, bolded lead title, infobox header, images with captions, and internal blue links, *then* the data delivered to Team A's browser contains none of Team B's article title, bolded lead title, infobox title, link destinations/text, or image URLs/file names/alt text/captions, while Team A still sees non-link prose, neutral blurred image placeholders, live approximate scrolling, click flashes, metrics, and unnamed trace nodes.
6. **Rollback & Dead-End Preservation**
   - *Given* a team's active path is `Start → A → B → C`, *when* the Driver rolls back directly to `A` (or clicks Back one step at a time), *then* `B` and `C` are marked `dead_end`, active hops become `1`, rollbacks increment by `1`, and the abandoned `B → C` branch remains visible in both the live minimap and the unblurred post-game tree.
7. **Live Drama Alerts Without Misfires**
   - *Given* a 2-team race is active:
     - *When* Team B moves forward, *then* Team A receives a `Move!` alert and click flash within 1 second.
     - *When* Team B rolls back `k` steps, *then* Team A receives a `Rollback!` alert reporting `k` steps.
     - *When* Team B returns to the Starting Page, *then* `Paths Crossed!` does **not** fire; *when* Team B lands on a non-Start article already visited by Team A, *then* `Paths Crossed!` fires once for that article and does not repeat on subsequent visits.
     - *When* Team B lands on an article linking directly to the Target (including via a redirect), *then* Team A receives `Match Point!` and Team B does **not**.
8. **Immediate Win, Per-Team Timers & Optional Runner-Up Finish**
   - *Given* Team A reaches the canonical Target first (including via a redirect), *then* Team A is immediately declared Winner and Team A's timer stops; if Team B chooses "Keep Playing to Finish", Team B's timer keeps running and Team A's trace stays hidden until Team B reaches Target or selects "View Full Reveal", at which point both full unblurred trees, timestamps, and the 3 deterministic awards are displayed.
9. **Disconnect Handling**
   - *Given* a race is in progress, *when* a non-Host Driver disconnects on a multi-player team, *then* Driver control automatically transfers to the next connected teammate; *when* the Host disconnects at any phase, *then* the game ends immediately and all remaining players are notified.
10. **Solo Mode & Wikipedia Attribution**
    - *Given* a player runs a Solo Time-Trial or a 2-Team Race, *then* Solo completes end-to-end with dead-end trace history, and every unredacted article view and the application footer display Wikipedia CC BY-SA 4.0 attribution and source article links.
11. **GCP Deployment Readiness**
    - *Given* the application is deployed to GCP, *then* two remote players can run a complete 2-team match end-to-end with no external database required.
