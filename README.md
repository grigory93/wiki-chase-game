# Wiki Chase

A real-time, head-to-head Wikipedia racing game for two teams (plus Solo Time-Trial mode), built in Python and designed to run locally or on **Google Cloud Run**.

## Highlights
- **Parallel Split-Screen Play:** Interactive Wikipedia pane on the left, live read-only opponent pane on the right.
- **"Redacted Prose" Fog of War:** Article titles, infobox headers, lead bolded subject, internal blue links, and images (including URLs, filenames, alt text, and captions) are redacted **server-side** before reaching the opposing team, while surrounding prose, live scrolling, click flashes, drama alerts (`Move!`, `Rollback!`, `Paths Crossed!`, `Match Point!`), and an unnamed branching minimap remain visible.
- **Strict Single-Path & Dead-End History:** Server-authoritative navigation (`link_id` only), 1-step Back or direct ancestor rollback, full branching trace history, and unblurred post-game reveal with 3 deterministic awards.
- **Zero Login, Zero Database:** Join with a nickname, auto-split into Team A & Team B, all state held cleanly in memory.

## Specification & Planning Docs
- [docs/spec/README.md](docs/spec/README.md)
- [docs/spec/001-v1-core-game/SPEC.md](docs/spec/001-v1-core-game/SPEC.md)
- [docs/spec/001-v1-core-game/plan.md](docs/spec/001-v1-core-game/plan.md)
- [docs/spec/001-v1-core-game/tasks.md](docs/spec/001-v1-core-game/tasks.md)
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

Because V1 keeps active room state in memory, deploy as a single container instance (`--max-instances=1`) with scale-to-zero (`--min-instances=0`) and 60-minute WebSocket timeout (`--timeout=3600`):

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
