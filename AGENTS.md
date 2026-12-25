# Wiki Chase — Agent Guide

Real-time Wikipedia link-racing game (2-Team race + Solo run). FastAPI + vanilla ES modules, deployed to Google Cloud Run from the **public** repo `grigory93/wiki-chase-game`.

## Stack Constraints (non-obvious)

- **No frontend build:** vanilla ES modules in `src/wiki_chase/static/js/`, one stylesheet, Jinja2 templates. No npm runtime deps, no CDNs.
- **No database, no login:** all room state lives in process memory, so Cloud Run runs `--max-instances=1`.
- **Tab identity uses `sessionStorage`, never `localStorage`**, so several local tabs can act as different players.
- Offline, deterministic tests use `tests/fakes.py` (`FakeWikiClient`). Keep client-side algorithms DOM-free (e.g. `treemap_layout.js`) so `node --test` can run them.
- Agent skills: `docs/TOOLS.md`; restore project-local skills with `npx skills install`.

## Commands

```bash
uv sync
uv run uvicorn wiki_chase.main:app --reload --port 8000
```

**Pre-push gate** (mirrors `.github/workflows/ci.yml`; formatting drift has broken CI before):

```bash
uv run ruff check src tests
uv run ruff format --check src tests     # fix: uv run ruff format src tests
uv run pytest -v
uv run pip-audit --skip-editable
```

**When touching JS:** `pytest` already runs `node --check` on every module, but the JS unit tests are not in CI, so run them locally:

```bash
node --test tests/js/*.test.mjs
```

**When touching scripts, CI, or infra:** run the secret scan and config validation steps from `ci.yml` locally (use `uv run python`, since system `python3` has no `yaml`):

```bash
bash -n deploy.sh scripts/gcp/*.sh
bash -c 'source scripts/gcp/common.sh && scan_for_secrets'
```

**UI changes:** verify in a real browser (`playwright-cli` or the `browser` subagent) against local uvicorn. Check for zero console/CSP errors, Driver/Viewer sync across two tabs, and keyboard navigation.

## Invariants (do not break)

Many are enforced by `tests/test_security.py` and `tests/test_access_gate.py`.

- **Strict CSP** (`script-src 'self'; style-src 'self'`): no inline `<script>`, inline handlers, `style="..."`, or `element.style.*`. Drive dynamic UI with classes, `hidden`, constructable stylesheets, or SVG geometry attributes.
- **Fog of war:** `ws_manager.py` payloads (`project_room_state`, `_own_article_payload`) are recipient-scoped. Never send the rival team's intermediate titles, draft picks, or meeting link/notes before `REVEAL`.
- **Server-authoritative moves:** clients send only opaque `link_id` / `node_id`. The server resolves them via `ArticleData.link_map` and enforces Driver-only actions.
- **Wikipedia input is untrusted:** all HTML goes through `wiki_sanitizer.py` (allowlist). `wiki_client.py` stays restricted to English Wikipedia, sends a Wikimedia-compliant `User-Agent`, bounds its cache, and retries only 429/502/503/504 while honoring `Retry-After`.
- **Access gate (`access_gate.py`):** zero imports from game modules. It is disabled when `WIKI_CHASE_ACCESS_CODE[_FILE]` is unset. Always reject `?code=` query unlocks (they would leak into Cloud Logging); only `/#code=` + `POST /access/unlock` unlock. Keep the per-IP, subnet, and global-surge limits.
- **WebSocket hardening:** keep room checks before `accept()`, `Origin` validation, per-IP handshake rate limits, the first-frame join timeout (`ws_join_timeout_seconds`), and separate unjoined/joined socket pools.
- **Public repo:** never commit `.env`, secrets, service-account keys, or Terraform state/tfvars. Pin every GitHub Action to a full 40-char SHA with a version comment. Keep the WIF CEL restrictions (`main` / `refs/tags/v*` + `cd.yml`), Binary Authorization on prod, and clean machine-readable stdout from `scripts/gcp/build.sh` and `deploy-env.sh` (logs go to stderr).

## UI & Copy

- **Game first:** maximize race space. Cut redundant banners, duplicate controls, and instructional walls of text.
- **Plain editorial voice:** no marketing taglines or developer jargon (e.g. not "rollback count", "abandoned dead-end branch"). Keep game vocabulary consistent: `Driver`, `Viewer`, `hops`, `moves`, `back`, `Trace`. Keep the Wikipedia CC BY-SA 4.0 attribution.
- **Accessibility:** WCAG 2.2 AA (text ≥ 4.5:1, UI/focus ≥ 3:1). Never use color alone for link states (visited/dead-end/suggested). Use roving `tabindex` for dense canvases and honor `prefers-reduced-motion`.
- **Desktop-first:** don't build mobile-specific layouts unless asked, but don't break narrow viewports.

## Workflow

Non-trivial features and infra/security work follow: `interview-me` → `idea-refine` (optional) → `spec-driven-development` → `planning-and-task-breakdown` → `incremental-implementation` + `test-driven-development` → review (`code-reviewer`, `security-auditor`, `accessibility-auditor` as relevant) → `code-simplification`. For bugs, write a failing regression test before the fix.

| Artifact | Location | Notes |
| :-- | :-- | :-- |
| Statement of intent | `docs/intent/<topic>.md` | Outcome, User, Why now, Success, Constraint, Out of scope |
| Idea one-pager | `docs/ideas/<topic>.md` | From `idea-refine` |
| Spec iteration | `docs/spec/NNN-<topic>/{SPEC,plan,tasks}.md` | Register in `docs/spec/README.md`. **Shipped iterations are immutable**: change behavior in a new iteration that references the old one. Set status to implemented when shipped. |
| Deferred ideas | `docs/BACKLOG.md` | Short, scannable entries matching existing style; move shipped items to *Shipped* |
| Decisions / ops | `docs/adr/NNN-<topic>.md`, `docs/runbooks/` | Major architecture, infra, and security decisions |

## Git & PRs

- Branch before the first commit (`feat/`, `fix/`, `chore/`, `docs/`); never commit to `main`.
- Use atomic Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore(security):`, …).
- Open the PR with `gh pr create` (summary, linked issue/spec, verification evidence), then `gh pr checks <n> --watch` until green.
- **Merging to `main` deploys** via `cd.yml`: Cloud Build → staging + smoke test → gated prod + smoke test.

## Boundaries

- Build only confirmed requirements; park extras in `docs/BACKLOG.md`.
- Ask before adding any Python/JS dependency or changing WebSocket message contracts.
