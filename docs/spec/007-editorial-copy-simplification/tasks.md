# Tasks: Editorial Copy Simplification

Source spec: [SPEC.md](./SPEC.md)  
Implementation plan: [plan.md](./plan.md)

## Task 1: Simplify HTML template copy (`index.html`, `access_gate.html`, `room.html`)

**Description:** Remove decorative marketing taglines, brand subtitles, and redundant kickers across all three templates; update mode labels to `Team race` / `Solo run`; tighten action buttons, placeholders, and helper guidance while preserving all JS-bound IDs, ARIA attributes, and Wikipedia CC BY-SA 4.0 attribution.

**Acceptance criteria:**
- [ ] Landing page removes `#hero-heading` ("Navigate from Start to Target—one blue link at a time."), `.brand-subtitle`, `"Live English Wikipedia"` pill, and redundant `"New Match"` / `"Have an Invite?"` kickers.
- [ ] Mode options read `Team race` and `Solo run` with concise plain-English descriptions.
- [ ] `access_gate.html` and `room.html` remove `.brand-subtitle` and replace `"Full Unblurred Reveal"`, `"Secretly Pick 1 Wikipedia Article"`, and verbose button labels with clean editorial copy.
- [ ] All JS-referenced IDs (`#lobby-phase-label`, `#pick-kicker`, `#countdown-kicker`, etc.) remain intact.

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest -q`
- [ ] Lint passes: `.venv/bin/ruff check src tests`

**Dependencies:** None

**Files likely touched:**
- `src/wiki_chase/templates/index.html`
- `src/wiki_chase/templates/access_gate.html`
- `src/wiki_chase/templates/room.html`

**Estimated scope:** Medium (3 files)

---

## Checkpoint: After Task 1
- [ ] `.venv/bin/pytest -q` passes
- [ ] Commit template slice cleanly

---

## Task 2: Rewrite backend awards and drama alerts (`awards.py`, `room_manager.py`, tests)

**Description:** Translate developer jargon in `awards.py` (`abandoned dead-end branch: N nodes`, `Highest rollback count: N rollbacks`) and `room_manager.py` (`rolled back N steps`) into plain, lively English, and add/update unit and template tests covering the new copy rules.

**Acceptance criteria:**
- [ ] `Biggest Rabbit Hole` detail uses plain English (e.g., `3 pages down a dead end.` / `1 page down a dead end.`).
- [ ] `Most Detours` detail uses plain English (e.g., `Went back 4 times.` / `Went back 1 time.`).
- [ ] `DramaAlert` messages read naturally on their own (`Team A moved to a new page.`, `Team A went back 2 steps.`, `Both teams crossed paths!`, `Match point — Team A is 1 click away!`).
- [ ] Tests verify the updated copy and ensure removed marketing taglines do not reappear.

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest -q`
- [ ] Lint passes: `.venv/bin/ruff check src tests`

**Dependencies:** Task 1

**Files likely touched:**
- `src/wiki_chase/awards.py`
- `src/wiki_chase/room_manager.py`
- `tests/test_awards.py`
- `tests/test_room_manager.py`
- `tests/test_api_and_ws.py`

**Estimated scope:** Medium (5 files)

---

## Checkpoint: After Task 2
- [ ] `.venv/bin/pytest -q` and `.venv/bin/ruff check src tests` pass
- [ ] Commit backend + test slice cleanly

---

## Task 3: Simplify dynamic client JS copy (`app.js`, `race.js`, `trace.js`, `link_nav.js`, `landing.js`, `previews.js`)

**Description:** Remove duplicated toast prefixes in `race.js`, replace developer jargon (`rollbacks`, `dead-end nodes`, `outgoing destinations`, `node`, `roll back`) with plain everyday words in tooltips, stats, inspector bars, and aria-labels, and tighten dynamic headings, banners, and validation messages across the client modules.

**Acceptance criteria:**
- [ ] `race.js` renders `alert.message` cleanly without doubling `"Paths Crossed"` or `"Match Point"` prefixes, and uses `"Went back"` instead of `"Rolled back"` in status pills/tooltips.
- [ ] `trace.js` uses `"pages"`, `"back"`, and `"dead ends"` instead of `"nodes"` and `"rollbacks"` in Reveal stats, inspector hints, and tooltips.
- [ ] `link_nav.js` uses `"links"` instead of `"outgoing destinations"` and `"dead ends"` instead of `"rolled-back dead ends"`.
- [ ] `app.js`, `landing.js`, and `previews.js` match the editorial chrome + lively moments register consistently.

**Verification:**
- [ ] Tests pass: `.venv/bin/pytest -q`
- [ ] Lint passes: `.venv/bin/ruff check src tests`
- [ ] Manual check: verify zero remaining instances of removed taglines or dev jargon via grep.

**Dependencies:** Task 2

**Files likely touched:**
- `src/wiki_chase/static/js/app.js`
- `src/wiki_chase/static/js/race.js`
- `src/wiki_chase/static/js/trace.js`
- `src/wiki_chase/static/js/link_nav.js`
- `src/wiki_chase/static/js/landing.js`
- `src/wiki_chase/static/js/previews.js`

**Estimated scope:** Medium (6 files)

---

## Checkpoint: Complete
- [ ] All tests and lint pass
- [ ] Five-axis code review passes with no unresolved Critical/Required findings
- [ ] Branch pushed and PR created
