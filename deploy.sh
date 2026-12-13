#!/usr/bin/env bash
set -euo pipefail

# Build and deploy Wiki Chase to Google Cloud Run (single-instance in-memory V1)
# Usage:
#   GCP_PROJECT_ID=my-project \
#   WIKI_CHASE_WIKI_USER_AGENT="WikiChase/0.1 (https://your-url; contact: you@domain.com)" \
#   ./deploy.sh
# Optional least-privilege service account:
#   GCP_SERVICE_ACCOUNT=wiki-chase-sa@my-project.iam.gserviceaccount.com ./deploy.sh
# Rollback:
#   GCP_PROJECT_ID=my-project GCP_REGION=us-central1 ./deploy.sh --rollback <REVISION_NAME>

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID to your Google Cloud project ID}"
REGION="${GCP_REGION:-us-central1}"
SERVICE_NAME="${GCP_SERVICE_NAME:-wiki-chase-game}"

if [[ "${1:-}" == "--rollback" ]]; then
  REVISION="${2:?Provide a Cloud Run revision name to roll back to}"
  echo "Rolling back ${SERVICE_NAME} in ${REGION} to revision ${REVISION}..."
  gcloud run services update-traffic "${SERVICE_NAME}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --to-revisions="${REVISION}=100"
  exit 0
fi

WIKI_USER_AGENT="${WIKI_CHASE_WIKI_USER_AGENT:?Set WIKI_CHASE_WIKI_USER_AGENT with a real contact URL/email per Wikimedia policy}"
if [[ "${WIKI_USER_AGENT}" == *"example.com"* ]]; then
  echo "ERROR: WIKI_CHASE_WIKI_USER_AGENT must not contain placeholder 'example.com'." >&2
  exit 1
fi

EXTRA_ARGS=()
if [[ -n "${GCP_SERVICE_ACCOUNT:-}" ]]; then
  EXTRA_ARGS+=("--service-account=${GCP_SERVICE_ACCOUNT}")
fi

echo "Deploying ${SERVICE_NAME} to Google Cloud Run (${PROJECT_ID} / ${REGION})..."

# Source: https://cloud.google.com/run/docs/triggering/websockets
# Custom ^|^ delimiter prevents commas inside User-Agent from splitting env vars.
gcloud run deploy "${SERVICE_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --source=. \
  --allow-unauthenticated \
  --max-instances=1 \
  --min-instances=0 \
  --concurrency=100 \
  --timeout=3600 \
  --cpu=1 \
  --memory=512Mi \
  --set-env-vars="^|^WIKI_CHASE_WIKI_USER_AGENT=${WIKI_USER_AGENT}" \
  "${EXTRA_ARGS[@]}"
