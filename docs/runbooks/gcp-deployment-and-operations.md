# Wiki Chase — GCP Deployment, Shipping & Operations Runbook

This runbook governs releasing, monitoring, troubleshooting, rolling back, and tearing down **Wiki Chase** on Google Cloud Platform (`wiki-2-teams-game`, `us-central1`).

---

## 1. Environments & Architecture

| Environment | Cloud Run Service | Binary Authorization | Purpose |
| :--- | :--- | :--- | :--- |
| **Staging** | `wiki-chase-game-staging` | Disabled (fast iteration) | Pre-production verification of immutable `@sha256` digest |
| **Production** | `wiki-chase-game` | Enabled (`default` → `ENFORCED_BLOCK_AND_AUDIT_LOG`) | Public player-facing service |

- **Artifact Registry:** `us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase/wiki-chase-game`
- **Service Accounts (Zero Default Compute SA, Zero JSON Keys):**
  - `wiki-chase-runtime@wiki-2-teams-game.iam.gserviceaccount.com` — Cloud Run runtime identity (zero project IAM roles)
  - `wiki-chase-builder@wiki-2-teams-game.iam.gserviceaccount.com` — Cloud Build execution identity (`CLOUD_LOGGING_ONLY`)
  - `wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com` — GitHub Actions keyless WIF deployer identity

---

## 2. Pre-Launch Checklist (`shipping-and-launch`)

### Code Quality & Security
- [ ] `ruff check src tests` and `ruff format --check src tests` pass
- [ ] `pytest -v` passes with zero failures
- [ ] `pip-audit --skip-editable` reports zero high/critical vulnerabilities
- [ ] Pre-flight secret scan (`scan_for_secrets`) is clean (zero `.env`, service account JSON keys, private keys, or tokens)
- [ ] Strict HTTP security headers verified on live responses (`CSP`, `HSTS`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`)
- [ ] WebSocket Cross-Site Hijacking Origin validation active
- [ ] Non-root read-only container (`appuser` UID `10001`), SLSA provenance `VERIFIED`, SPDX 2.3 SBOM exported, and Production Binary Authorization enforced

### Infrastructure & Observability
- [ ] `WIKI_CHASE_WIKI_USER_AGENT` set to real contact URL (`WikiChase/0.1 (https://github.com/grigory93/wiki-chase-game)`) — no `example.com` placeholder
- [ ] Single-instance WebSocket configuration verified (`--max-instances=1`, `--min-instances=0`, `--timeout=3600`, `--concurrency=100`, `--workers 1`)
- [ ] Startup & liveness probes configured on `GET /health` (Cloud Run GFE reserves `/healthz` on external requests)
- [ ] Cloud Monitoring HTTPS uptime check (`wiki-chase-game-health-uptime`) active
- [ ] Cloud Monitoring PromQL alert policies active across both `wiki-chase-game` and `wiki-chase-game-staging` (5xx SLO fast burn, P95 latency, OOM memory >= 90%, CPU > 85%, 4xx surge, >3x traffic surge, >3x FinOps billable instance time surge)
- [ ] Cloud Billing monthly FinOps budget and notification channels configured
- [ ] Rollback procedure tested / ready (`scripts/gcp/rollback.sh`)

---

## 2b. Access Passcode Management (GCP Secret Manager)

Both Staging and Production are protected by the isolated passcode access gate (`src/wiki_chase/access_gate.py`) backed by GCP Secret Manager secret `wiki-chase-access-code` mounted at `/run/secrets/access-code/code`:
- **Host access:** Required on `/`, `POST /api/rooms`, and arbitrary `/api/wiki/*` calls.
- **Invited players:** Opening a live `/room/<CODE>` invite link enters frictionlessly without a passcode prompt and grants a room-scoped session for `/api/wiki/*` while that room stays active.
- **View or rotate via CLI:**
  ```bash
  # Show current passcode and ready-to-share Staging/Prod /#code=... fragment unlock links
  GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh show

  # Set a custom memorable passphrase (>= 8 chars)
  GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh set "my-new-passphrase"

  # Emergency rotation (generates new random passcode; immediately invalidates all prior host cookies)
  GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh rotate
  ```
- **View or rotate via GCP Console:** **Security → Secret Manager → `wiki-chase-access-code` → View secret value / New Version**.
- **Zero-log fragment links (`/#code=...`):** Share links use RFC 3986 URL fragments (`/#code=<ENCODED>`) rather than query strings (`/?code=...` is rejected with HTTP `400` by default unless `WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK=true`). Browser fragments are never transmitted in HTTP request lines or recorded in Cloud Run GFE `requests` logs; `static/js/access_gate.js` immediately scrubs the fragment via `history.replaceState` and submits `POST /access/unlock`. Rotate immediately via `./scripts/gcp/access-code.sh rotate` if a link is ever shared publicly.

---

## 3. Release Workflow (Automated & Manual)

### Automated (GitHub Actions Keyless WIF)
Merging to `main` (or pushing a `v*` tag, or triggering **CD (Google Cloud Run)** via `workflow_dispatch`) executes:
1. **Verified Cloud Build & SBOM** (`scripts/gcp/build.sh`) — runs secret scan, `ruff`, `pytest`, `pip-audit`, Docker build, Artifact Registry push with SLSA provenance (`VERIFIED`), and SPDX 2.3 SBOM export.
2. **Staging Deploy & Smoke Test** (`scripts/gcp/deploy-env.sh --env staging` + `scripts/gcp/smoke-test.sh`) — verifies `/health`, access gate & `?code=` block, `/`, security headers, immutable `/assets/*`, `POST /api/rooms`, live Wikimedia search, and WebSocket room join.
3. **Production Deploy & Smoke Test** (`scripts/gcp/deploy-env.sh --env prod` + `scripts/gcp/smoke-test.sh`) — promotes the exact `@sha256:<HEX>` digest with `--binary-authorization=default`.

### Manual Release from Workstation
```bash
export GCP_PROJECT_ID=wiki-2-teams-game
export GCP_REGION=us-central1

# 1. Build verified image + export SPDX 2.3 SBOM
DIGEST_URI="$(./scripts/gcp/build.sh)"

# 2. Deploy & smoke-test Staging
STAGING_URL="$(./scripts/gcp/deploy-env.sh --env staging --image "${DIGEST_URI}")"
./scripts/gcp/smoke-test.sh "${STAGING_URL}"

# 3. Promote exact digest to Production (Binary Authorization enforced) & smoke-test
PROD_URL="$(./scripts/gcp/deploy-env.sh --env prod --image "${DIGEST_URI}")"
./scripts/gcp/smoke-test.sh "${PROD_URL}"
```

---

## 4. Staged Rollout Decision Thresholds & Error Budget Gate

### Rollout Thresholds (First 60 Minutes Post-Deploy)
| Metric | Advance / Healthy (Green) | Hold & Investigate (Yellow) | Roll Back Immediately (Red) |
| :--- | :--- | :--- | :--- |
| **5xx Error Rate** | Within 10% of baseline (< 0.1%) | 10–100% above baseline | > 2x baseline or sustained > 1% |
| **P95 Latency** | <= 500 ms (within 20% of baseline) | 20–50% above baseline | > 50% above baseline or > 1500 ms |
| **Container Memory (P95)** | < 75% of 512Mi | 75–89% of 512Mi | >= 90% (OOM Exit 137 risk) |
| **Client JS / WS Errors** | Zero new error types | < 0.1% of sessions | > 0.1% of sessions or WS join failures |

### Error Budget Release Gate (99.9% Monthly Availability SLO)
- **Budget remaining > 20%:** Ship normally; monitor every rollout for 60 minutes.
- **Budget remaining 0–20%:** Slow rollouts only; require staging soak before prod promotion.
- **Budget exhausted (0%):** Freeze non-reliability changes until root causes are fixed and SLO recovers.

---

## 5. Rollback Playbook (Target RTO < 2 Minutes)

### Trigger Conditions
- 5xx error rate > 2x baseline or Availability SLO Fast Burn alert fires
- Smoke test fails or WebSocket room joins fail
- Container OOMKilled (Exit 137) or startup/liveness probe failures
- Security vulnerability discovered in active revision

### Instant Traffic Rollback
```bash
# Automatically roll back Production to the previous ready Cloud Run revision and verify:
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/rollback.sh --env prod

# Or roll back to a specific named revision:
GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./deploy.sh --rollback <REVISION_NAME>
```

### List Recent Revisions
```bash
gcloud run revisions list \
  --service=wiki-chase-game \
  --project=wiki-2-teams-game \
  --region=us-central1 \
  --limit=10 \
  --format="table(metadata.name,status.conditions[0].status,metadata.creationTimestamp)" \
  --quiet
```

> **State note:** V1 holds active rooms in memory (no database migrations to revert). Traffic rollback completes in < 30 seconds; players in interrupted rooms simply create/rejoin a fresh room.

---

## 6. Monitoring, Cloud Logging (LQL) & Troubleshooting

### Useful Cloud Logging Queries (LQL)
```bash
# Recent Production errors & warnings
gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name="wiki-chase-game" AND severity>=WARNING' \
  --project=wiki-2-teams-game --limit=30 --format="table(timestamp,severity,textPayload,httpRequest.status,httpRequest.requestUrl)" --quiet

# Recent Production 5xx HTTP requests
gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name="wiki-chase-game" AND httpRequest.status>=500' \
  --project=wiki-2-teams-game --limit=20 --quiet

# Binary Authorization audit / denial logs
gcloud logging read \
  'logName:"cloudaudit.googleapis.com%2Fpolicy" OR protoPayload.serviceName="binaryauthorization.googleapis.com" OR protoPayload.status.message:"Binary Authorization"' \
  --project=wiki-2-teams-game --limit=10 --format=json --quiet
```

### Inspecting SLSA Provenance, Attestations & Vulnerabilities
```bash
# Check SLSA build provenance and package vulnerabilities on an immutable digest
gcloud artifacts docker images describe "<IMAGE_URI@sha256:HEX>" \
  --show-provenance --show-package-vulnerability \
  --project=wiki-2-teams-game --quiet

# List Binary Authorization attestations attached to the digest
gcloud container binauthz attestations list \
  --artifact-url="https://<IMAGE_URI@sha256:HEX>" \
  --project=wiki-2-teams-game --quiet
```

### Attaching Notification Channels, FinOps Budgets & Cloud Logging Cost Controls
- **Alert Notification Channels:** Create an email, Slack, or PagerDuty channel in Cloud Monitoring and re-run `GCP_ALERT_CHANNELS="projects/wiki-2-teams-game/notificationChannels/<ID>" GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/bootstrap.sh` (which non-destructively `PATCH`es all 14 prod + staging policies), or set `alert_notification_email = "ops@example.com"` in Terraform.
- **Cloud Billing Monthly FinOps Budget:** Set `billing_account_id = "<012345-6789AB-CDEF01>"` and `monthly_budget_usd = 25` in Terraform (`infra/terraform/monitoring.tf`) to enforce `50%`, `90%`, and `100%` actual + `100%` forecasted spend alerts against `wiki-2-teams-game`.
- **Cloud Logging Cost Hygiene (`_Default` Exclusions):** Cloud Logging provides 50 GiB/month of free ingestion per project. If sustained unauthenticated bot probing ever elevates `cloud_run_revision` request log volume, add a `_Default` sink exclusion or sampling filter (for example, sampling routine `200`/`304` static `/assets/*` or `/health` requests while retaining all `status>=400` and `cloudaudit.googleapis.com` logs).
  > **Important:** After a log bucket has been upgraded to use Observability Analytics, it **cannot be downgraded** to remove the analytics capability.

---

## 7. Resource Cleanup & Teardown

Cloud Run services, Artifact Registry storage, and Cloud Build staging buckets are attached to an active billing account (even when idle within free tiers). **Always confirm explicitly before deleting resources:**

```bash
# Delete Cloud Run services
gcloud run services delete wiki-chase-game-staging --region=us-central1 --project=wiki-2-teams-game --quiet
gcloud run services delete wiki-chase-game --region=us-central1 --project=wiki-2-teams-game --quiet

# Delete Artifact Registry repository
gcloud artifacts repositories delete wiki-chase --location=us-central1 --project=wiki-2-teams-game --quiet

# Delete Cloud Build staging bucket
gcloud storage rm -r gs://wiki-2-teams-game-cb-source --project=wiki-2-teams-game --quiet
```
