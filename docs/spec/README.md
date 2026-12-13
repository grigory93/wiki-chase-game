# Specs

Each spec-driven development iteration lives in its own folder:

```text
docs/spec/
└── NNN-short-name/
    ├── SPEC.md    # What & why: goals, scope, behavior, acceptance criteria
    ├── plan.md    # How: architecture, technical approach, risks
    └── tasks.md   # Ordered, verifiable implementation tasks
```

- `NNN` is a zero-padded sequence number (`001`, `002`, ...) so iterations sort chronologically.
- A shipped iteration's folder is not rewritten; changes to existing behavior go in a new iteration that references the earlier one.
- Follow-up notes, known edge cases, and deferred ideas live in [docs/BACKLOG.md](../BACKLOG.md) until promoted into a new iteration.

## Iterations

| # | Folder | Status |
| :-- | :-- | :-- |
| 001 | [001-v1-core-game](./001-v1-core-game/SPEC.md) | V1 implemented, audited, and locally verified |
