# Implementation Plan: Wiki Chase (2 Teams Game) — V1

**Source Spec:** [SPEC.md](./SPEC.md) (Iteration `001-v1-core-game`, v1.1)

---

## 1. Overview

We are building **Wiki Chase**, a real-time 2-team (and Solo Time-Trial) Wikipedia racing web application in Python 3.12+ using **FastAPI**, **WebSockets**, **`httpx`**, **`beautifulsoup4` + `lxml`**, and **Pydantic v2**, serving a lightweight **Vanilla HTML/CSS/ES-Module** frontend with zero Node build step. All active match state lives in memory, supporting local two-window same-browser testing (`localhost:8000`) and single-container deployment to **Google Cloud Run**.

---

## 2. Architecture Decisions & Official Sources

1. **Backend Framework — FastAPI + Native WebSockets + Lifespan:**
   - FastAPI handles both HTTP routes and `/ws/{room_code}` WebSocket connections in one async process.
   - Application startup/shutdown (shared `httpx.AsyncClient` and periodic idle-room cleanup task) uses FastAPI's `lifespan` async context manager rather than deprecated `@app.on_event` hooks.
   - *Source:* https://fastapi.tiangolo.com/advanced/events/ and https://fastapi.tiangolo.com/advanced/websockets/
2. **Wikipedia Integration — MediaWiki Action API (`formatversion=2`):**
   - Strictly allowlist `https://en.wikipedia.org/w/api.php` (eliminates SSRF attack surface).
   - Article fetch: `action=parse&page=...&prop=text|displaytitle|links&redirects=true&formatversion=2&format=json` resolves redirects to a canonical title and returns article HTML.
   - Eligibility validation: `action=query&titles=...&redirects=1&prop=pageprops|linkshere&ppprop=disambiguation&lhnamespace=0&lhlimit=10&formatversion=2&format=json` verifies existence (`ns=0`), non-disambiguation, and incoming links, combined with sanitized outgoing body link count (`>= 10`).
   - Random eligible pick: batched `generator=random&grnnamespace=0&grnfilterredir=nonredirects&grnlimit=10` checked against eligibility rules.
   - Redirect-aware Match Point: once Target is assigned, fetch incoming redirect aliases once via `action=query&titles=<target>&prop=redirects&rdnamespace=0&rdlimit=500&formatversion=2&format=json`, enabling `O(1)` Match Point detection per page visit without extra per-hop API calls.
   - Search autocomplete: `action=opensearch&search=...&namespace=0&limit=10&format=json`.
   - Bounded in-memory LRU+TTL cache (`max_entries=200`, `ttl=1800s`) keeps repeat visits and rollbacks fast (`<5ms`) and respects Wikimedia API rate limits with a compliant `User-Agent`.
   - *Sources:* https://www.mediawiki.org/wiki/API:Parsing_wikitext, https://www.mediawiki.org/wiki/API:Query, https://www.mediawiki.org/wiki/API:Redirects, https://www.mediawiki.org/wiki/API:Opensearch
3. **Server-Authoritative Navigation & Server-Side Obfuscation:**
   - When sanitizing an article, each eligible `ns=0` link is assigned a deterministic sequential ID (`L1`, `L2`, ...) and stored in `article.link_map: dict[str, str]`. Raw `href` attributes are removed from the own-team HTML to prevent middle-click/new-tab bypasses.
   - Client `navigate` messages send **only** `{expected_node_id, link_id}` — never an arbitrary destination title. The server resolves `link_id` strictly against the team's current active article's `link_map`.
   - Opponent redaction happens server-side on a cloned DOM tree **before** serialization: main title, infobox titles/headers, bolded subject mentions in the lead paragraph, every internal blue link (replaced with fixed-approximate-width `<span class="redacted-link" data-link-id="...">`), and every image (replaced with neutral blurred placeholder boxes stripping `src`, `srcset`, `alt`, `title`, and captions).
   - Every WebSocket `room_state` snapshot is projected per recipient team so opponent titles, picks, and `link_map` never cross the wire until `REVEAL`.
4. **Per-Tab Identity for Local Two-Window Testing:**
   - Each browser tab generates and stores its `client_token` in **`sessionStorage`** (never `localStorage`), so opening two windows/tabs in the same browser creates two completely independent players while preserving reconnect identity across accidental reloads in that tab.
5. **Frontend Architecture & Visual System:**
   - Editorial "Encyclopedia Racing" aesthetic: crisp warm paper canvas (`#faf9f6`), deep ink (`#1a1d21`), authentic Wikipedia link blue (`#2058b8`), cobalt accent for Team A (`#1d4ed8`), terracotta accent for Team B (`#c2410c`), clean borders, zero generic purple gradients.
   - Modular Vanilla ES modules (`app.js`, `race.js`, `trace.js`) with explicit state rendering, ARIA live regions for alerts, keyboard-accessible links (`role="button"`, `tabindex="0"`, Enter/Space support), and SVG branching trace tree visualization.
   - Wikipedia CC BY-SA 4.0 attribution footer + source article links on every unredacted pane and post-game reveal node.
6. **Security & Hardening:**
   - Allowlist HTML sanitization (`BeautifulSoup` + `lxml`) strips `<script>`, `<style>`, `<iframe>`, `<object>`, `<embed>`, `<form>`, inline `on*` handlers, and non-HTTPS/non-Wikimedia `src` URLs.
   - HTTP security headers middleware sets `Content-Security-Policy` (restricting scripts to `'self'` and images to `'self' https://upload.wikimedia.org data:`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
   - Strict Pydantic validation on all HTTP and WebSocket inputs; structured `{"error": {"code": ..., "message": ...}}` responses with zero stack traces leaked to clients.
   - Per-IP/connection throttling for room creation and scroll events.
7. **GCP Cloud Run Deployment & CI/CD:**
   - Single slim Python 3.12 non-root container listening on `$PORT` (default `8080`).
   - Cloud Run deployed with `--max-instances=1`, `--min-instances=0`, `--concurrency=100`, `--timeout=3600`, `--allow-unauthenticated` so all in-memory rooms share one instance while scaling to zero when idle.
   - Client WebSocket auto-reconnect with exponential backoff seamlessly recovers from Cloud Run's 60-minute WebSocket timeout or transient network drops.
   - GitHub Actions CI runs `ruff check`, `ruff format --check`, `pytest` with coverage, dependency audit, and Docker image build verification.
   - *Source:* https://cloud.google.com/run/docs/triggering/websockets and https://cloud.google.com/run/docs/container-contract

---

## 3. Repository Structure

```text
wiki-chase-game/
├── docs/spec/
│   ├── README.md
│   └── 001-v1-core-game/
│       ├── SPEC.md
│       ├── plan.md
│       └── tasks.md
├── .github/workflows/ci.yml
├── .dockerignore
├── .env.example
├── Dockerfile
├── deploy.sh
├── pyproject.toml
├── src/wiki_chase/
│   ├── __init__.py
│   ├── config.py
│   ├── models.py
│   ├── wiki_sanitizer.py
│   ├── wiki_client.py
│   ├── awards.py
│   ├── room_manager.py
│   ├── ws_manager.py
│   ├── main.py
│   ├── templates/
│   │   ├── index.html
│   │   └── room.html
│   └── static/
│       ├── css/styles.css
│       └── js/
│           ├── app.js
│           ├── race.js
│           └── trace.js
└── tests/
    ├── fakes.py
    ├── test_wiki_sanitizer.py
    ├── test_wiki_client.py
    ├── test_awards.py
    ├── test_room_manager.py
    ├── test_api_and_ws.py
    └── test_security.py
```

---

## 4. API & WebSocket Contract

### HTTP Endpoints
- `GET /` — Landing page (Create Room / Join Room).
- `GET /room/{room_code}` — Unified game room shell.
- `POST /api/rooms` — Body: `{mode: "two_team" | "solo", time_limit_seconds: int | null}`. Returns `201` `{room_code, join_url}`.
- `GET /api/wiki/search?q=<query>` — Returns `{results: [{title, url}]}`.
- `GET /api/wiki/random` — Returns `{title, display_title}`.
- `GET /healthz` — Returns `200` `{"status": "ok"}`.

### WebSocket `/ws/{room_code}`
- **Client → Server:**
  - `join`: `{type, nickname, client_token}`
  - `host_assign_teams`: `{type}`
  - `host_reshuffle_teams`: `{type}`
  - `host_confirm_teams`: `{type}`
  - `pick_page`: `{type, title}` (in Solo mode, accepts `{type, start_title, target_title}`)
  - `navigate`: `{type, expected_node_id, link_id}` (never accepts arbitrary target!)
  - `rollback`: `{type, expected_node_id, target_ancestor_id}` (or `steps: 1` via parent node ID)
  - `scroll_sync`: `{type, scroll_ratio}` (clamped `[0.0, 1.0]`, throttled)
  - `team_handoff_driver`: `{type, target_player_id}`
  - `runner_up_action`: `{type, action: "continue" | "reveal"}`
  - `host_play_again`: `{type}`
- **Server → Client (Projected per Recipient):**
  - `room_state`: Authoritative room snapshot (opponent titles/picks stripped to `null` until `REVEAL`).
  - `own_article`: `{node_id, display_title, canonical_title, source_url, html, active_path}`
  - `opponent_article`: `{node_id, redacted_title_chars, html, active_hops, total_moves, rollbacks}`
  - `opponent_scroll`: `{scroll_ratio}`
  - `teammate_scroll`: `{scroll_ratio}` (Driver → Teammate Viewers)
  - `opponent_click_flash`: `{link_id}`
  - `drama_alert`: `{kind: "move" | "rollback" | "paths_crossed" | "match_point", team_id, message, steps}`
  - `match_reveal`: `{teams, awards, start_title, target_title, source_urls}`
  - `room_ended`: `{reason}` (e.g., Host disconnected)
  - `error`: `{code, message}`

---

## 5. Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Opponent leaks via lead bold text, image URLs, alt text, or captions | High | Dedicated server-side DOM redactor + exhaustive unit tests asserting zero leakage of titles, link targets, image URLs, filenames, alt text, and captions in serialized opponent HTML & WS snapshots |
| Client forging navigation target or stale-tab parallel paths | High | Server-side `link_map` lookup by `link_id` only + mandatory `expected_node_id` match + `href` removal on links |
| Wikipedia API latency or rate-limiting during live play | Medium | Bounded LRU+TTL cache (`200` entries), compliant `User-Agent`, batched `generator=random`, single upfront redirect-alias fetch for Target, clean retryable error without mutating game state |
| Cloud Run 60-minute WebSocket timeout or brief network drop | Medium | Exponential-backoff WS reconnect with `sessionStorage` `client_token` and immediate authoritative resync on reconnect |
| XSS from untrusted Wikipedia HTML or user nicknames | High | Strict allowlist HTML sanitizer on backend, `textContent` / escaping for all user strings on frontend, strict CSP header |
| Same-browser 2-window testing colliding on player identity | Medium | Per-tab `sessionStorage` token generation + verified in multi-tab live browser testing |
