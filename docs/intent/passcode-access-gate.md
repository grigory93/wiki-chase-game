# Confirmed Statement of Intent: Passcode Access Gate for Public Cloud Run Deployment

- **Outcome:** Protect the public Cloud Run deployments (Staging & Production) from arbitrary/uninvited internet access using a single rotatable shared passcode stored in GCP Secret Manager, while keeping joining a hosted game completely frictionless via room invite links.
- **User:** The host (and anyone given the passcode or `/?code=...` unlock link) creating games, plus ad-hoc friends/teammates joining live games via `/room/<CODE>`.
- **Why now:** Wiki Chase is live on public `*.run.app` URLs with open room creation and Wikipedia proxy access.
- **Success:**
  1. Unauthenticated visitors to `/`, `POST /api/rooms`, and `/api/wiki/*` are blocked (clean branded passcode prompt on `/`, HTTP 401 on APIs), with rate-limiting on failed passcode attempts.
  2. Entering the passcode (or opening `/?code=...`, which immediately redirects to `/` to strip the code from the URL/history) sets a signed `HttpOnly` cookie so hosts stay unlocked without re-entering it.
  3. Players opening a valid `/room/<CODE>` invite link for an active game enter straight into the room with zero passcode prompt and can use `/api/wiki/*` within that active room session (invalid `/room/<BOGUS>` codes grant no access).
  4. Both Staging and Production read the passcode from GCP Secret Manager (`wiki-chase-access-code`) via least-privilege secret-scoped IAM, paired with a simple `scripts/gcp/access-code.sh` (`show` / `set` / `rotate`) helper (plus GCP Console access), while local dev remains open when unset.
  5. Access control lives behind a clean, architecturally isolated module boundary so it can be pulled and replaced with a more robust solution later without touching game logic.
- **Constraint:** Minimal requirements only (no extra features beyond passcode protection), least friction for invited players, zero user accounts/DB, strict CSP & existing security headers preserved, and Cloud Run `/health` uptime checks remain unblocked.
- **Out of scope:** Google Sign-In / OAuth / IAP / email allowlists, user accounts, multi-code admin UI, per-user revocation, or custom domain/Cloud Armor WAF.
