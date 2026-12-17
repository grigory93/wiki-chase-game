# Wiki Chase

A real-time, head-to-head Wikipedia link-racing game for two teams (plus Solo Time-Trial mode), built in Python and designed to run locally or on **Google Cloud Run**.

## Highlights
- **Focused Game-First Workspace:** High-contrast dark-ink game HUD framing a spacious warm-paper Wikipedia reading canvas—giving 100% of the screen to your team's active race without split-screen clutter.
- **Section-Grouped Left Link Navigator:** Every article's eligible outgoing Wikipedia links are parsed and organized by section (`Overview`, `Quick Facts`, and article headings) so players can hop immediately or click **Locate (`⌖`)** to scroll and highlight any link in context—without a keyword search box that would trivialize gameplay.
- **Non-Overlapping Interactive Dual-Trace & Fog of War:** Track your own branching path (clicking any earlier ancestor node or `← Back` to roll back detours) alongside your opponent's live hidden-title branching trace (`?`) and non-blocking drama alerts (`Move`, `Rollback`, `Paths Crossed!`, `Match Point!`)—with zero leakage of opponent article titles before Post-Game Reveal.
- **Strict Single-Path & Post-Game Reveal:** Server-authoritative navigation (`link_id` only), full dead-end branch history, unblurred side-by-side post-game trace trees, and 3 deterministic awards (`Winner`, `Biggest Rabbit Hole`, `Most Detours`).
- **Zero Login, Zero Database:** Join with a nickname, auto-split into Team A & Team B, all state held cleanly in memory.

## Specification, Architecture & Operations Docs
- [docs/spec/README.md](docs/spec/README.md)
- [docs/spec/001-v1-core-game/SPEC.md](docs/spec/001-v1-core-game/SPEC.md)
- [docs/spec/002-v2-focused-ui-ux/SPEC.md](docs/spec/002-v2-focused-ui-ux/SPEC.md)
- [docs/spec/003-gcp-cicd-deploy/SPEC.md](docs/spec/003-gcp-cicd-deploy/SPEC.md)
- [docs/spec/009-gcp-public-repo-hardening/SPEC.md](docs/spec/009-gcp-public-repo-hardening/SPEC.md)
- [docs/adr/001-gcp-cicd-cloud-run-architecture.md](docs/adr/001-gcp-cicd-cloud-run-architecture.md)
- [docs/adr/002-public-repo-gcp-hardening.md](docs/adr/002-public-repo-gcp-hardening.md)
- [docs/runbooks/gcp-deployment-and-operations.md](docs/runbooks/gcp-deployment-and-operations.md)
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

## CI/CD & Deploy to Google Cloud Run

Wiki Chase ships to **Google Cloud Run** via a verified supply-chain pipeline:
- **Cloud Build (`cloudbuild.yaml`)**: Secret scan, `ruff`, `pytest`, `pip-audit`, multi-stage container build, Artifact Registry push with SLSA provenance (`requestedVerifyOption: VERIFIED`), and SPDX 2.3 SBOM export.
- **Staged Immutable Promotion**: Deploys the immutable `@sha256` digest to **Staging** (`wiki-chase-game-staging`) for automated HTTP + WebSocket smoke testing, then promotes the exact verified digest to **Production** (`wiki-chase-game`) with **Binary Authorization** (`ENFORCED_BLOCK_AND_AUDIT_LOG`).
- **Keyless GitHub Actions CD (`.github/workflows/cd.yml`)**: Authenticates via OIDC Workload Identity Federation (zero JSON keys) and dedicated least-privilege service accounts.
- **Single-Instance WebSocket Runtime**: Because active room state lives in memory, both environments deploy with `--max-instances=1`, `--min-instances=0`, `--concurrency=100`, `--timeout=3600`, and `/health` probes.

```bash
# 1. One-time idempotent GCP bootstrap (APIs, Artifact Registry, SAs, IAM, WIF, Cloud Monitoring alerts)
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/bootstrap.sh

# 2. Verified Cloud Build + deploy to Staging (with automated HTTP + WebSocket smoke test)
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./deploy.sh --env staging

# 3. Enable Production Binary Authorization (after first verified Cloud Build)
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/setup-binauthz.sh

# 4. Promote / deploy to Production (with Binary Authorization & smoke test)
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./deploy.sh --env prod

# Instant zero-downtime rollback (auto-selects previous ready revision or accepts an explicit revision)
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./deploy.sh --rollback

# View or rotate the invite-only access passcode stored in GCP Secret Manager
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh show
GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh rotate
```

See [docs/runbooks/gcp-deployment-and-operations.md](docs/runbooks/gcp-deployment-and-operations.md) for the full Shipping & Launch checklist, SLO thresholds, monitoring queries, and troubleshooting guide, and [infra/terraform/README.md](infra/terraform/README.md) for Terraform IaC.

## Attribution
Wikipedia article content is retrieved live from [English Wikipedia](https://en.wikipedia.org/) and licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) by Wikipedia contributors.

### Restoring Project Agent Skills
Project-scoped agent skills are tracked in `skills-lock.json` (while `.agents/skills/` is git-ignored):

```bash
npx skills install
```
