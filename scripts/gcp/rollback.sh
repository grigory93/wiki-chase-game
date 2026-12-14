#!/usr/bin/env bash
# Instant zero-downtime Cloud Run traffic rollback + post-rollback smoke verification.
# Usage:
#   GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
#     ./scripts/gcp/rollback.sh --env prod [--revision <REVISION_NAME>]

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_project

TARGET_ENV="prod"
REVISION=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      TARGET_ENV="${2:?Missing value for --env}"
      shift 2
      ;;
    --revision)
      REVISION="${2:?Missing value for --revision}"
      shift 2
      ;;
    *)
      log_error "Unknown argument: $1"
      exit 1
      ;;
  esac
done

SERVICE_NAME="$(service_name_for_env "${TARGET_ENV}")"

if [[ -z "${REVISION}" ]]; then
  log_info "Discovering previous ready revision for ${SERVICE_NAME}..."
  CURRENT_REV="$(
    gcloud run services describe "${SERVICE_NAME}" \
      --project="${GCP_PROJECT_ID}" \
      --region="${GCP_REGION}" \
      --format="value(status.traffic[0].revisionName)" \
      --quiet
  )"
  REVISION="$(
    gcloud run revisions list \
      --service="${SERVICE_NAME}" \
      --project="${GCP_PROJECT_ID}" \
      --region="${GCP_REGION}" \
      --filter="status.conditions.type=Ready AND status.conditions.status=True" \
      --sort-by="~metadata.creationTimestamp" \
      --format="value(metadata.name)" \
      --limit=10 \
      --quiet | awk -v cur="${CURRENT_REV}" '$0 != cur { print; exit }'
  )"
  if [[ -z "${REVISION}" ]]; then
    log_error "No previous ready revision found to roll back to (current: ${CURRENT_REV})."
    exit 1
  fi
fi

log_info "Routing 100% traffic on ${SERVICE_NAME} (${GCP_REGION}) to revision ${REVISION}..."
gcloud run services update-traffic "${SERVICE_NAME}" \
  --project="${GCP_PROJECT_ID}" \
  --region="${GCP_REGION}" \
  --to-revisions="${REVISION}=100" \
  --quiet

SERVICE_URL="$(
  gcloud run services describe "${SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" \
    --region="${GCP_REGION}" \
    --format="value(status.url)" \
    --quiet
)"

log_info "Running post-rollback smoke test against ${SERVICE_URL}..."
if [[ -z "${WIKI_CHASE_ACCESS_CODE:-}" ]]; then
  WIKI_CHASE_ACCESS_CODE="$(
    gcloud secrets versions access latest \
      --secret="${GCP_ACCESS_CODE_SECRET}" \
      --project="${GCP_PROJECT_ID}" \
      --quiet 2>/dev/null || true
  )"
  export WIKI_CHASE_ACCESS_CODE
fi
"${SCRIPT_DIR}/smoke-test.sh" "${SERVICE_URL}"
log_info "Rollback complete and verified: ${SERVICE_NAME} -> ${REVISION}"
