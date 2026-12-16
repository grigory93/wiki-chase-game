# Editorial Copy Simplification

## Problem Statement
How might we strip away AI-sounding marketing fluff and developer jargon across Wiki Chase so friends and coworkers on a call—including occasional first-timers—can jump in, play, and read results effortlessly, while keeping the game's core terms (`Driver`, `hops`, `Trace`, `moves`, `back`) and live race energy?

## Recommended Direction
**Editorial Chrome, Lively Moments (Split-Register).** Static interface elements—headers, forms, buttons, stats, tooltips, and error messages—adopt a calm, understated **Wikipedia Editorial** voice: short, plain English with decorative taglines deleted and developer jargon translated into everyday words. Dynamic game events—mode names (`Team race` / `Solo run`), countdown, live race alerts, winner banners, and post-game awards—keep a light, human game pulse so the app still feels fun and reactive without ever tipping into cheesy hype.

Existing guidance for first-time invitees (access gate instructions, lobby waiting status, Driver pick note, empty-state prompts) stays intact, tightened into crisp single-sentence cues. Redundant or doubled strings (like `"Paths Crossed · Paths Crossed! ..."` and `"Secret Page Selection"` above `"Secretly Pick 1 Wikipedia Article"`) are deduplicated so every line earns its space.

## Key Assumptions to Validate
- [ ] **Split-register tone feels cohesive, not jarring** — Verify every visible string reads naturally across a full 2-team match and solo run.
- [ ] **Removing decorative blocks preserves visual balance** — Verify landing, access gate, and room views render cleanly after removing `#hero-heading`, `.brand-subtitle`, and redundant `.stage-kicker` elements.
- [ ] **First-time invitees still know what to do** — Confirm invite-link join, waiting, Driver pick note, and race cues remain clear without extra modals or tutorials.

## MVP Scope
- **Templates:** `index.html`, `access_gate.html`, `room.html`
- **Backend copy:** `awards.py`, `room_manager.py`
- **Client JS copy:** `app.js`, `race.js`, `trace.js`, `link_nav.js`, `landing.js`, `previews.js`
- **Tests:** Add/update tests verifying plain-English award details, deduplicated alerts, and rendered template copy.

## Not Doing (and Why)
- **Zero-chrome stripping** — Removing all personality makes a multiplayer game feel sterile; live moments need light action reinforcement.
- **Adding new first-timer tutorial hints or modals** — Risks re-introducing over-explained clutter; refine existing cues instead.
- **Renaming internal code/identifiers** — Internal terms (`rollback`, `dead_end`, `nodes`) do not affect players and renaming them adds churn without user value.
- **Rewriting Wikipedia attribution** — Required by CC BY-SA 4.0; keep it short and accurate.
