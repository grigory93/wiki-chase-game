# Specs

Each spec-driven development iteration lives in its own folder:

```text
docs/
├── intent/
│   └── <topic-name>.md   # Pre-spec confirmed statement of intent (from interview-me)
├── spec/
│   └── NNN-<topic-name>/
│       ├── SPEC.md       # What & why: goals, scope, behavior, acceptance criteria
│       ├── plan.md       # How: architecture, technical approach, risks
│       └── tasks.md      # Ordered, verifiable implementation tasks
└── BACKLOG.md            # Deferred ideas and follow-up notes
```

- `NNN` is a zero-padded sequence number (`001`, `002`, ...) so iterations sort chronologically.
- A shipped iteration's folder is not rewritten; changes to existing behavior go in a new iteration that references the earlier one.
- Pre-spec statements of intent (produced via `interview-me`) live in [docs/intent/](../intent/) and may inform one or more spec iterations.
- Follow-up notes, known edge cases, and deferred ideas live in [docs/BACKLOG.md](../BACKLOG.md) until promoted into a new iteration.

## Iterations

| # | Folder | Status |
| :-- | :-- | :-- |
| 001 | [001-v1-core-game](./001-v1-core-game/SPEC.md) | V1 implemented, audited, and locally verified |
| 002 | [002-v2-focused-ui-ux](./002-v2-focused-ui-ux/SPEC.md) | V2 implemented, audited, and browser-verified |
| 003 | [003-gcp-cicd-deploy](./003-gcp-cicd-deploy/SPEC.md) | GCP CI/CD pipeline, BinAuthz & Cloud Run staging/prod deployed and verified |
| 004 | [004-passcode-access-gate](./004-passcode-access-gate/SPEC.md) | Isolated passcode access gate & Secret Manager deployed and verified |
| 005 | [005-group-play-polish](./005-group-play-polish/SPEC.md) | V3 implemented, audited, and browser-verified (late joins, team links/notes, Reveal effects, Trace UX) |
| 006 | [006-intuitive-race-ux](./006-intuitive-race-ux/SPEC.md) | V4 implemented, audited, and browser-verified (decluttered race UI, Rival Telemetry, scout-first Page Links, link memory, Viewer pings & Wikipedia previews) |
| 007 | [007-editorial-copy-simplification](./007-editorial-copy-simplification/SPEC.md) | Editorial copy simplification implemented, tested, and reviewed |
| 008 | [008-ui-clarity-and-target-matches](./008-ui-clarity-and-target-matches/SPEC.md) | Lobby clarity, player identity, Driver draft broadcast & target-word Matches tab implemented and tested |
| 009 | [009-gcp-public-repo-hardening](./009-gcp-public-repo-hardening/SPEC.md) | Public-repository GCP security, supply-chain, WIF/IAM, access-gate, WebSocket & FinOps hardening implemented, audited, and verified |
| 010 | [010-wiki-page-treemap](./010-wiki-page-treemap/SPEC.md) | Implemented, audited, and browser-verified (2-layer Spotlight Treemap, whole-page term counting, Sibling Rail, Display popover, Hover-Intent Peek — Issue #20) |
| 011 | [011-chess-mode](./011-chess-mode/SPEC.md) | Implemented, audited, and browser-verified (Team Chess turn-based mode, Fischer clocks, Scorched-Earth blocking, Fog/Open toggle, Final Move equalizer — Issue #21) |
