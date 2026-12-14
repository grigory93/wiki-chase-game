# Wiki Chase

A real-time, head-to-head Wikipedia link-racing game for two teams (plus Solo Time-Trial mode), built in Python and designed to run locally or on **Google Cloud Run**.

## Highlights
- **Focused Game-First Workspace:** High-contrast dark-ink game HUD framing a spacious warm-paper Wikipedia reading canvas—giving 100% of the screen to your team's active race without split-screen clutter.
- **Section-Grouped Left Link Navigator:** Every article's eligible outgoing Wikipedia links are parsed and organized by section (`Overview`, `Quick Facts`, and article headings) so players can hop immediately or click **Locate (`⌖`)** to scroll and highlight any link in context—without a keyword search box that would trivialize gameplay.
- **Non-Overlapping Interactive Dual-Trace & Fog of War:** Track your own branching path (clicking any earlier ancestor node or `← Back` to roll back detours) alongside your opponent's live hidden-title branching trace (`?`) and non-blocking drama alerts (`Move`, `Rollback`, `Paths Crossed!`, `Match Point!`)—with zero leakage of opponent article titles before Post-Game Reveal.
- **Strict Single-Path & Post-Game Reveal:** Server-authoritative navigation (`link_id` only), full dead-end branch history, unblurred side-by-side post-game trace trees, and 3 deterministic awards (`Winner`, `Biggest Rabbit Hole`, `Most Detours`).
- **Zero Login, Zero Database:** Join with a nickname, auto-split into Team A & Team B, all state held cleanly in memory.

## Specification & Planning Docs
- [docs/spec/README.md](docs/spec/README.md)
- [docs/spec/001-v1-core-game/SPEC.md](docs/spec/001-v1-core-game/SPEC.md)
- [docs/spec/002-v2-focused-ui-ux/SPEC.md](docs/spec/002-v2-focused-ui-ux/SPEC.md)
- [docs/spec/002-v2-focused-ui-ux/plan.md](docs/spec/002-v2-focused-ui-ux/plan.md)
- [docs/spec/002-v2-focused-ui-ux/tasks.md](docs/spec/002-v2-focused-ui-ux/tasks.md)
- [docs/BACKLOG.md](docs/BACKLOG.md) — known edge cases, follow-up decisions, and future improvements

## Local Development

Managed with [`uv`](https://docs.astral.sh/uv/) (Python 3.12+):

```bash
uv sync
uv run uvicorn wiki_chase.main:app --reload --port 8000
```

### Two-Window Local Testing
1. Open **Window 1** to `http://localhost:8000`, create a **2-Team Race** room as `Alice`, and copy the invite link.
2. Open **Window 2** (even in the same browser — each tab uses isolated `sessionStorage` identity) to the invite link and join as `Bob`.
3. Click **Assign Teams Randomly** → **Confirm Teams & Pick Pages** in Window 1.
4. Pick a secret Wikipedia article in each window (or click **Random Article**) and race!

## Quality Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -v
uv run pip-audit
```

## Deploy to Google Cloud Run

Because active room state lives in memory, deploy as a single container instance (`--max-instances=1`) with scale-to-zero (`--min-instances=0`) and 60-minute WebSocket timeout (`--timeout=3600`):

```bash
chmod +x deploy.sh
GCP_PROJECT_ID=your-gcp-project-id GCP_REGION=us-central1 ./deploy.sh
```

To roll back to a previous Cloud Run revision:

```bash
GCP_PROJECT_ID=your-gcp-project-id GCP_REGION=us-central1 ./deploy.sh --rollback <REVISION_NAME>
```

## Attribution
Wikipedia article content is retrieved live from [English Wikipedia](https://en.wikipedia.org/) and licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) by Wikipedia contributors.

### Restoring Project Agent Skills
Project-scoped agent skills are tracked in `skills-lock.json` (while `.agents/skills/` is git-ignored):

```bash
npx skills install
```
