# Wiki Race (2 Teams Game) — V1 Specification

**Project:** `wiki-race-game`  
**Status:** Draft v1.0  
**Stack:** Python 3.12+ (FastAPI, WebSockets, `httpx`, `beautifulsoup4`/`lxml`, `uv`) + Vanilla HTML/CSS/JS  
**Deployment:** Local (`localhost:8000`) & Google Cloud Run (single container, in-memory)

---

## 1. Overview & Goals

**Wiki Race** is a real-time, head-to-head Wikipedia racing game for two teams (plus a Solo Time-Trial mode). Teams race from a **Starting** English Wikipedia article to a **Target** English Wikipedia article using only internal blue article links.

What makes Wiki Race distinct from traditional solo Wiki Game clones:
1. **Parallel Split-Screen Play:** Each team sees their own interactive Wikipedia pane on the left and a live, read-only view of the opponent's pane on the right.
2. **"Redacted Prose" Fog of War:** On the opponent's half, the article title and all internal blue links are redacted/blurred **server-side**, while the surrounding article prose, live scrolling, click flashes, rollback alerts, hop count, and unnamed branch-tree remain visible—turning the opponent's progress into a live detective puzzle without letting teams copy exact hops.
3. **Full Branching Trace History:** Teams follow strictly one active path at a time, can roll back 1 step or directly to any ancestor on their active path, and every abandoned dead-end branch is preserved in a branching tree for both the live minimap and the unblurred post-game reveal.
4. **Zero-Friction Setup & Zero-DB Runtime:** No login required; players join a room with a nickname, get randomly split into Team A and Team B, and run entirely in memory locally or on a single Cloud Run instance.

### Non-Goals (Out of Scope for V1)
- No Generative AI features (all game mechanics, alerts, and awards are deterministic).
- No user accounts, login, or persistent database (all rooms and match traces live in memory).
- No multi-language Wikipedia support (English Wikipedia `en.wikipedia.org` only in V1).
- No tactical power-ups, sabotage abilities, or reaction emotes in V1.
- No multi-instance horizontal scaling (single Cloud Run instance pinned to `max-instances=1`).

---

## 2. Game Modes & Match Lifecycle

### 2.1 Supported Modes
1. **2-Team Race (Primary):** Two teams (Team A vs. Team B) race in parallel from the same Starting page to the same Target page.
2. **Solo Time-Trial:** Single player/team races the clock from Start to Target using the exact same game engine, trace tree, and post-game summary.

### 2.2 Match State Machine

```mermaid
stateDiagram-v2
    [*] --> LOBBY: Host creates room
    LOBBY --> PAGE_PICK: Host clicks "Assign Teams & Start"
    PAGE_PICK --> COUNTDOWN: Both teams lock picks & coin-flip decides Start/Target
    COUNTDOWN --> RACING: 3-2-1-GO completes
    RACING --> FINISHED_CONTINUE: First team reaches Target (Runner-up chooses "Keep Playing")
    RACING --> REVEAL: First team wins & Runner-up clicks "Reveal" (or time cap expires)
    FINISHED_CONTINUE --> REVEAL: Runner-up reaches Target, clicks "Reveal", or time cap expires
    REVEAL --> LOBBY: Host clicks "Play Again" (keeps room & players)
```

### 2.3 Phase-by-Phase Flow

#### Phase 1: Lobby (`LOBBY`)
- **Create Room:** Any user visits `/` and clicks **Create Room** (choosing `2-Team Race` or `Solo Time-Trial`, plus optional settings: match time limit [default `10 min` or `Unlimited`] and Fog-of-War preset [default `Redacted Titles & Links`]).
- **Join Room:** Room gets a short, shareable 6-character code (e.g., `WIKI42`) and join URL (`/room/WIKI42`), plus a separate **Spectator Link** (`/room/WIKI42?role=spectator`).
- Players join by entering a **nickname** (unique within the room). No authentication required.
- **Team Assignment:** When all players are ready in the lobby, the Room Host clicks **Assign Teams & Start Setup**:
  - The server **randomly splits all non-spectator players evenly into Team A and Team B** (for 2 players—including 2-window local testing—1 goes to Team A and 1 to Team B).
  - The first player assigned to each team becomes that team's initial **Driver**; any additional teammates become read-only **Teammate Viewers** with a **Hand Off / Take Driver Control** button.
  - Host can optionally click **Reshuffle Teams** before proceeding if desired.

#### Phase 2: Secret Page Pick & Coin Flip (`PAGE_PICK`)
- Each team's Driver secretly selects **1 English Wikipedia article** (visible to their own teammates, hidden from the opponent):
  - **Autocomplete Search:** Powered by Wikipedia's OpenSearch/Search API.
  - **Random Button:** Fetches a validated random main-namespace article (excluding stubs, disambiguation pages, and pages with fewer than 10 outgoing blue links).
- **Validation Rules:**
  - Must resolve to a valid `ns=0` canonical English Wikipedia article.
  - Must not be a disambiguation page.
  - Must have outgoing internal blue links.
  - If both teams secretly pick the exact same canonical article, the second team to lock in is prompted to choose a different page (without revealing the first team's pick until conflict resolution—actually, simply telling the second team "That article is already taken, pick another!" keeps it playful, or auto-replacing only if requested; prompting the second team to repick is cleanest).
- **Coin-Flip Reveal:** Once both teams lock in their picks, the server randomly selects with 50/50 probability:
  - One article → **Starting Page**
  - The other article → **Target Page**
- Both teams see a brief coin-flip animation revealing the Starting Page and Target Page, followed by a synchronized `3, 2, 1, GO!` countdown (`COUNTDOWN`).
- *(In Solo mode, the player picks or randomizes 2 distinct articles and starts immediately.)*

#### Phase 3: Parallel Race (`RACING`)
- Both teams start on the canonical **Starting Page** at `t = 0`.
- Each team's **Driver** clicks internal blue links on their left pane to navigate; all Teammate Viewers on that team stay live-synced to the Driver's page and scroll position.
- Both teams simultaneously observe the opponent's progress on their right pane (subject to the active Fog-of-War rules).
- **Strict Single-Path Rule:** A team can only follow **one active path** at all times. Every navigation or rollback request must include `expected_node_id` matching the server's authoritative `current_node_id`; clicks from duplicate tabs or stale pages are rejected and the client automatically resyncs to the team's active page.

#### Phase 4: Win Condition & Optional Runner-Up Finish (`FINISHED_CONTINUE` → `REVEAL`)
- **Immediate Winner:** The first team to reach the canonical **Target Page** wins immediately. A match-wide banner announces the winner, elapsed time, active hop count, and total moves.
- **Runner-Up Choice:** The second team immediately sees two buttons:
  1. **Keep Playing to Finish:** The runner-up continues navigating toward the Target while the winning team's full trace **remains obfuscated** (preventing spoilers). The winning team can watch the runner-up finish live.
  2. **End & View Full Reveal:** Transitions the room immediately to `REVEAL`.
- If a configured time cap expires before either team finishes (or while the runner-up is continuing), the match transitions to `REVEAL` showing each team's unfinished active path and dead-end branches.

#### Phase 5: Unblurred Reveal & Awards (`REVEAL`)
- Both teams' full branching trace trees are **completely unblurred** and shown side-by-side:
  - Active/winning path highlighted clearly.
  - Every abandoned dead-end branch preserved and labeled with article titles.
- **Interactive Timeline Replay:** A play/pause + timeline scrubber replays both teams' parallel moves, rollbacks, and drama events chronologically.
- **Deterministic Post-Game Awards:**
  - **Champion / Winner** — First team to reach the Target.
  - **Shortest Path** — Fewest active hops on the winning/completed path (if both finish).
  - **Biggest Rabbit Hole** — Deepest abandoned dead-end branch (most consecutive steps rolled back).
  - **Most Detours** — Highest total rollback count.
  - **Closest Call** — Reached Match Point (1 click away) or crossed paths shortly before the finish.
- **Play Again:** Host can reset the room to `LOBBY` without forcing players to rejoin.

---

## 3. UI Views & Obfuscation Design

### 3.1 Team Split-Screen Layout
Every team member (Driver and Teammate Viewers) sees:
- **Top HUD Bar:**
  - Starting Page → Target Page pill (always visible so teams never forget the target).
  - Live match timer + remaining time (if time cap enabled).
  - Team A & Team B quick counters (Active Hops, Total Moves, Rollbacks) + Driver indicator / "Take Driver Control" control.
  - Toggleable/docked **Live Dual-Trace Minimap** (compact SVG branching graph showing Own Team labeled nodes vs. Opponent `?` nodes + dead-end branches).
- **Left Pane (~50% width) — Own Team Interactive View:**
  - Navigation bar: `← Back` button + clickable **Active Path Breadcrumb** (click any ancestor node to roll back directly to it).
  - Current sanitized Wikipedia article (readable title, prose, images, clickable blue internal links).
  - Read-only indicator banner for Teammate Viewers (links highlighted on hover/click by Driver, not clickable by Viewers).
- **Right Pane (~50% width) — Opponent Live View (Obfuscated):**
  - Live read-only mirror of the opponent's current Wikipedia page rendered from the **server-redacted HTML payload**:
    - **Redacted / Blurred:** Main article title, infobox title/header, and **every internal blue link inside the article body** (replaced server-side with fixed-character-width redacted/blurred pills so layout and paragraph heights remain faithful).
    - **Visible:** Surrounding non-link article prose, paragraph structure, live synchronized scroll position, animated click flash on the specific redacted link block when clicked, time on current page, hop count, rollback count, and opponent's unnamed branching trace tree.
  - **Live Drama Alerts Overlay:** Non-blocking animated toast/pulse banners on relevant events.
- **Configurable Fog-of-War Presets (Host Lobby Setting):**
  - `Redacted Titles & Links` *(Default)* — Server redacts titles and blue links; prose visible.
  - `Full Page Blur` — Entire opponent article text blurred; live scroll silhouette, click flashes, stats, and unnamed trace tree visible.
  - `Open View` — No redaction (casual / playtesting mode).

### 3.2 Spectator / TV View
- Accessed via `/room/{code}?role=spectator` (or choosing "Join as Spectator").
- Full split-screen showing **Team A (left)** and **Team B (right)** side-by-side with live scroll, click flashes, drama alerts, and full dual-trace minimap.
- Unredacted by default (with a one-click toggle to view in Redacted mode if projected in a room where players might glance at it).

### 3.3 Live Drama Alerts (Deterministic)
All alerts are computed authoritatively on the server and broadcast over WebSocket:

| Alert | Trigger | Visible To | Visual Treatment |
| :--- | :--- | :--- | :--- |
| **`Move!`** | Opponent navigates forward to a new article | Watching team + Spectators | Animated flash on the clicked redacted link pill + subtle `Move!` pulse on opponent header |
| **`Rollback!`** | Opponent clicks Back or jumps to an ancestor | Watching team + Spectators | Distinct amber/red pulse badge (`↩ Rolled back N step(s)!`) + dead-end branch visually dims on minimap |
| **`Paths Crossed!`** | A team lands on an article currently occupied by—or previously visited by—the other team | Both teams + Spectators | High-energy banner (`⚔️ Paths Crossed!`) without revealing *which* article if it's from history |
| **`Match Point!`** | A team lands on an article whose sanitized outgoing blue links directly contain the Target page | Opponent + Spectators *(and optionally subtle tension indicator; does NOT highlight which link is the target!)* | Electric pulse badge (`⚡ Opponent is on Match Point — 1 click away!`) to maximize race tension without giving away the answer |

*(Design note on `Match Point!`: Notifying the opponent & spectators—and showing a general "⚡ Match Point!" alert without highlighting the winning link—creates intense urgency without acting as a free cheat indicator.)*

---

## 4. Wikipedia Rules, Fetching & Sanitization

### 4.1 Allowed vs. Disallowed Links
- **Allowed:** Internal blue links (`href="/wiki/..."`) in main article namespace (`ns=0`) located inside the **main article body** (including lead section, body paragraphs, tables, lists, "See also", and the **infobox**).
- **Stripped / Non-clickable:**
  - Wikipedia chrome (navbar, search bar, left sidebar, footer, language links, edit links).
  - **Categories** bar (`#catlinks`) and **Navboxes** (`.navbox`, `.vertical-navbox`, `.sistersitebox`, `.metadata`).
  - **References / Footnotes / External Links** sections (`#References`, `#External_links`, `#Notes`, `.reflist`, `sup.reference`).
  - Red links (`a.new`, non-existent articles).
  - Non-article namespaces (`File:`, `Help:`, `Wikipedia:`, `Special:`, `Talk:`, `Portal:`, `Template:`, `Category:`, `Module:`).
  - External URLs (`http://`, `https://`, protocol-relative links).
- **Browser Reading:** Normal browser reading (including scrolling and native browser find) is allowed in V1.

### 4.2 Server-Side Fetching, Canonicalization & Redaction Pipeline
1. **Wikipedia API Client (`httpx.AsyncClient`):**
   - Uses MediaWiki Action API (`https://en.wikipedia.org/w/api.php`) with `redirects=1` and a compliant descriptive `User-Agent` header (`WikiRaceGame/1.0 (local-dev; contact: ...)`).
   - Fetches parsed HTML (`action=parse&prop=text|displaytitle|links|properties&redirects=1`) and resolves redirects to a single **canonical title** (e.g., `Bananas` → `Banana`).
   - Maintains a bounded in-memory LRU cache (`max_entries=200`, TTL `30 min`) so repeat visits, rollbacks, and both teams hitting the same article serve in `<5ms` without hammering Wikipedia.
2. **HTML Sanitizer (`BeautifulSoup` + `lxml`):**
   - Strips scripts, inline event handlers, styles that break layout, and disallowed sections listed in §4.1.
   - Rewrites every valid internal `ns=0` link to `<a class="wiki-link" data-link-id="L42" data-target="Switzerland">Switzerland</a>` (removing raw `href` so browser middle-click / open-in-new-tab cannot bypass the single-path rule!).
   - Extracts the set of outgoing target titles (or checks canonical target match) to evaluate **`Match Point!`**.
3. **Server-Side Opponent Redactor (Zero-Leak Security):**
   - Clones the sanitized HTML for the opponent view.
   - Replaces the article title and infobox header text with fixed-length placeholder blocks (`█` / blurred spans of matching approximate character count).
   - Replaces every `a.wiki-link` element with `<span class="redacted-link" data-link-id="L42" style="--chars: 11">███████████</span>`, completely stripping `data-target` and link inner text **before serialization**.
   - Result: Even inspecting WebSocket frames or Chrome DevTools on the opponent pane reveals zero opponent link targets or titles, while `data-link-id` still lets the opponent's browser flash the exact redacted pill that was clicked!

---

## 5. Trace Tree & Rollback Data Model

Each team maintains an authoritative branching tree of visited pages (`TeamTrace`) plus a chronological `EventLog`.

```python
class TraceNode(BaseModel):
    node_id: str                  # e.g. "n_0", "n_1", ...
    parent_id: str | None         # None for Starting Page
    canonical_title: str          # Resolved Wikipedia canonical title
    display_title: str            # Human-readable title
    depth: int                    # Active path hop count from Start (0 for Start)
    status: Literal["active", "ancestor", "dead_end", "target"]
    entered_at_ms: int            # Milliseconds since race start
    left_at_ms: int | None = None
    clicked_link_id: str | None = None  # Link ID clicked on parent to reach this node

class TraceEvent(BaseModel):
    seq: int
    timestamp_ms: int
    team_id: Literal["A", "B"]
    kind: Literal["move", "rollback", "win"]
    from_node_id: str | None
    to_node_id: str
    clicked_link_id: str | None = None
    steps_rolled_back: int = 0
```

### Rollback Semantics
- **Forward Move (`move`):** Driver clicks `data-link-id` on `current_node_id`. Server creates a new child `TraceNode` attached to `current_node_id`, updates previous node status from `active` → `ancestor`, sets new node as `current_node_id` (`active` or `target`), increments `total_moves`, and broadcasts `Move!` (+ `Paths Crossed!` / `Match Point!` / `Win!` as applicable).
- **1-Step Back (`rollback`):** Driver clicks `← Back`. Server moves `current_node_id` to `current_node.parent_id`, marks the abandoned node as `dead_end`, increments `total_moves` and `rollback_count`, and broadcasts `Rollback!` (`steps=1`).
- **Direct Ancestor Rollback (`rollback`):** Driver clicks any ancestor `target_ancestor_id` along the current active path (`Start → ... → target_ancestor → ... → current`). Server verifies `target_ancestor_id` is a strict ancestor of `current_node_id`, marks every node strictly between `target_ancestor_id` and `current_node_id` (inclusive of `current_node_id`) as `dead_end`, sets `current_node_id = target_ancestor_id` (`active`), increments `total_moves` and `rollback_count`, and broadcasts `Rollback!` (`steps=k`).
- **Metrics:**
  - `active_hops`: `current_node.depth` (net steps from Start on the current path).
  - `total_moves`: total forward moves + rollback actions.
  - `rollback_count`: total number of rollback actions.
  - `dead_end_nodes`: count of nodes marked `dead_end`.

---

## 6. Real-Time Protocol (HTTP + WebSockets)

### 6.1 HTTP Endpoints
- `GET /` — Landing page (Create Room / Join Room).
- `GET /room/{room_code}` — Game UI shell (handles Lobby, Page Pick, Split-Screen Race, Spectator, and Reveal views).
- `POST /api/rooms` — Create a new room (mode, time limit, fog preset); returns `{room_code, join_url, spectator_url}`.
- `GET /api/wiki/search?q=...` — Proxy to Wikipedia OpenSearch for page pick autocomplete.
- `GET /api/wiki/random` — Returns a validated random English Wikipedia article summary.
- `GET /healthz` — Cloud Run readiness/liveness health check (`200 OK`).

### 6.2 WebSocket Endpoint (`/ws/{room_code}`)
Each browser tab maintains one WebSocket connection with automatic reconnect + full state resync on reconnect.

**Client → Server Messages:**
- `join` `{nickname, role: "player" | "spectator", client_token}`
- `host_assign_teams` `{}` / `host_reshuffle_teams` `{}`
- `team_take_driver` `{}` / `team_handoff_driver` `{target_player_id}`
- `pick_page` `{title}` (secretly locks team's initial pick)
- `navigate` `{expected_node_id, target_title, link_id}` (Driver only)
- `rollback` `{expected_node_id, target_ancestor_id}` (Driver only)
- `scroll_sync` `{scroll_ratio: float}` (Driver only, throttled ~150ms to mirror scroll smoothly to Teammate Viewers and Opponent's right pane)
- `runner_up_action` `{action: "continue" | "reveal"}`
- `host_play_again` `{}`

**Server → Client Messages (Tailored per Recipient Role & Team!):**
- `room_state` — Full authoritative state snapshot (lobby roster, teams, roles, match phase, timers, both trace trees—with **opponent titles stripped to `null` until `REVEAL`**!).
- `own_article` — Sanitized interactive HTML + `node_id` + active breadcrumb for own team.
- `opponent_article` — Server-redacted HTML + `node_id` + stats for opponent pane (or unredacted for Spectator).
- `opponent_scroll` — `{scroll_ratio}` for live scroll mirroring.
- `opponent_click_flash` — `{link_id}` triggers brief highlight animation on the redacted pill right before the opponent's page transitions.
- `drama_alert` — `{kind: "move" | "rollback" | "paths_crossed" | "match_point", team_id, message, meta}`.
- `match_reveal` — Full unblurred traces, complete `event_log`, and computed awards.
- `error` — `{code, message}` (e.g., `STALE_NODE`, `NOT_DRIVER`, `DUPLICATE_PICK`).

---

## 7. Architecture, Project Structure & Testing

### 7.1 Repository Layout
```text
wiki-race-game/
├── docs/
│   └── spec/
│       ├── README.md           # Spec-driven iteration conventions
│       └── 001-v1-core-game/   # One folder per iteration
│           ├── spec.md         # What & why (this document)
│           ├── plan.md         # How: architecture & implementation approach
│           └── tasks.md        # Ordered, verifiable implementation tasks
├── pyproject.toml              # uv-managed Python 3.12+ project & dependencies
├── Dockerfile                  # Slim production container for GCP Cloud Run
├── deploy.sh                   # One-command gcloud run deploy script
├── src/
│   └── wiki_race/
│       ├── main.py             # FastAPI app, HTTP routes, WebSocket handler
│       ├── models.py           # Pydantic state models (Room, Team, TraceNode, Events)
│       ├── room_manager.py     # In-memory RoomStore + TTL expiration + single-path engine
│       ├── wiki_client.py      # Async httpx MediaWiki client + LRU cache + random picker
│       ├── wiki_sanitizer.py   # HTML sanitizer + server-side opponent redactor + Match Point check
│       ├── awards.py           # Deterministic post-game badges & stats calculation
│       ├── templates/
│       │   ├── index.html      # Landing / Create / Join page
│       │   └── room.html       # Unified Lobby, Page Pick, Split-Screen, Spectator & Reveal UI
│       └── static/
│           ├── css/styles.css  # Split-screen layout, redacted link pills, alerts, animations
│           └── js/
│               ├── app.js      # WebSocket client, state router, reconnect handling
│               ├── race.js     # Split-screen renderer, scroll sync, click flashes, rollback
│               └── trace.js    # Live SVG branching tree minimap & post-game timeline replay
└── tests/
    ├── test_wiki_sanitizer.py  # Stripping rules, zero-leak redaction, Match Point detection
    ├── test_trace_engine.py    # Single-path enforcement, 1-step & ancestor rollback, dead ends
    ├── test_room_lifecycle.py  # Lobby random split, secret pick + coin flip, win + continue
    ├── test_awards.py          # Deterministic awards & stats edge cases
    └── test_websocket_e2e.py   # FastAPI TestClient 2-team parallel WebSocket integration tests
```

### 7.2 Local Development & 2-Window Testing
- Start server with one command:
  ```bash
  uv run uvicorn wiki_race.main:app --reload --port 8000
  ```
- Open **Window 1** to `http://localhost:8000`, create a room as `Alice`, and copy the join link.
- Open **Window 2** to the join link as `Bob`.
- Click **Assign Teams & Start** in Window 1 → Alice is placed on Team A (Driver) and Bob on Team B (Driver).
- Optionally open **Window 3** to `/room/{code}?role=spectator` to verify Spectator mode.

### 7.3 GCP Cloud Run Deployment
- **Container:** Python 3.12-slim Docker image running `uvicorn wiki_race.main:app --host 0.0.0.0 --port ${PORT:-8080}`.
- **Cloud Run Configuration (In-Memory WebSocket Safe):**
  - `--max-instances=1` (ensures all WebSocket clients and room lookups hit the same in-memory process).
  - `--min-instances=0` (scales to zero when idle for near-zero cost).
  - `--concurrency=100` (supports dozens of concurrent rooms/players on one instance).
  - `--timeout=3600` (keeps WebSocket connections alive up to 60 minutes).
  - `--session-affinity` (extra safety for connection stickiness).
  - `--allow-unauthenticated` (public web game access).
- **Memory & Cleanup Safeguards:**
  - Background cleanup task evicts inactive rooms after 2 hours of idle time.
  - Bounded Wikipedia article LRU cache (`200` articles max) prevents unbounded RAM growth.

---

## 8. Acceptance Criteria (V1 Definition of Done)
1. **Lobby & Team Split:** Two (or more) players can create/join a room via nickname without login, get randomly split into Team A and Team B, and optionally join as Spectators.
2. **Secret Pick & Coin Flip:** Each team secretly selects an English Wikipedia page (via autocomplete or Random); once both lock in, the server randomly assigns Start and Target and begins a synchronized countdown.
3. **Strict Single-Path Navigation:** Only a team's active Driver can navigate; stale tab/page clicks are rejected by the server; Teammate Viewers remain live-synced and can take/hand off Driver control.
4. **Zero-Leak Obfuscation:** On the opponent's half of the split screen, article titles and internal blue links are redacted **server-side** (verified by unit tests inspecting serialized opponent payloads), while surrounding prose, live scrolling, click flashes, rollback alerts, and unnamed trace nodes update in real time.
5. **Rollback & Dead-End Branch Tracking:** Both 1-step Back and direct ancestor rollback mark abandoned nodes as `dead_end` and preserve them visibly on the live minimap and unblurred post-game tree.
6. **Live Drama Alerts:** `Move!`, `Rollback!`, `Paths Crossed!`, and `Match Point!` fire accurately in real time.
7. **Win, Optional Continue & Reveal:** First team to reach the Target wins immediately; the runner-up can continue playing (with winner's trace still hidden) or open the full unblurred side-by-side reveal with timeline replay and awards.
8. **Solo Mode:** Single-player time-trial works end-to-end with full dead-end trace history.
9. **Local & GCP Ready:** Automated test suite passes (`uv run pytest`), local 2-window testing works on `localhost:8000`, and `Dockerfile` builds and runs cleanly for Cloud Run deployment.
