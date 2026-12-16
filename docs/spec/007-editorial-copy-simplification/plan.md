# Implementation Plan: Editorial Copy Simplification

Source spec: [docs/spec/007-editorial-copy-simplification/SPEC.md](./SPEC.md)

## Overview

Apply the Split-Register Editorial copy pass across three thin, independently testable slices: HTML templates, backend messages/awards, and client JS dynamic copy. Each slice preserves all functional DOM hooks, accessibility attributes, core game vocabulary, and Wikipedia attribution, and is verified with `pytest` and `ruff` before committing.

## Architecture Decisions

- **Keep internal wire contracts unchanged:** WebSocket message types (`rollback`, `drama_alert`), JSON fields (`rollback_count`, `dead_end_count`, `nodes`), and `Award.key` values stay identical so frontend/backend compatibility and existing tests are unaffected.
- **Remove decorative DOM elements cleanly rather than leaving empty containers:** Delete `#hero-heading` / `.intro-block`, `.brand-subtitle`, and redundant `.stage-kicker` elements only where JS does not query them by ID. Keep elements with JS-referenced IDs (`#lobby-phase-label`, `#pick-kicker`, `#countdown-kicker`) and give them concise editorial copy.
- **Single source of truth for alert phrasing:** `room_manager.py` owns the human-readable `DramaAlert.message`; `race.js` renders `alert.message` directly without prepending a duplicate `"Paths Crossed · "` / `"Match Point · "` prefix.

## Task List

### Phase 1: Templates
- [ ] Task 1: Simplify copy in `index.html`, `access_gate.html`, and `room.html`

### Checkpoint: Templates
- [ ] `.venv/bin/pytest -q` passes; HTML renders cleanly with no missing JS-bound IDs

### Phase 2: Backend Copy & Tests
- [ ] Task 2: Rewrite award details in `awards.py` and drama alerts in `room_manager.py`, plus add/update tests

### Checkpoint: Backend Copy
- [ ] `.venv/bin/pytest -q` and `.venv/bin/ruff check src tests` pass

### Phase 3: Client JS Copy & Final Verification
- [ ] Task 3: Simplify dynamic UI copy in `app.js`, `race.js`, `trace.js`, `link_nav.js`, `landing.js`, and `previews.js`

### Checkpoint: Complete
- [ ] All acceptance criteria met
- [ ] Five-axis code review completed
- [ ] PR opened from `feat/editorial-copy-simplification`

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Removing a template element that JS queries via `getElementById` | High | Verify every removed element has zero JS references before deleting |
| Breaking existing test assertions on copy or HTML | Med | Run `.venv/bin/pytest -q` after every slice |
| Accidentally staging user's unrelated `docs/BACKLOG.md` changes | Med | Stage files explicitly by path; verify `git status` before every commit |
