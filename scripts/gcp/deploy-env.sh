#!/usr/bin/env bash
# Deploy an immutable @sha256 container digest to Cloud Run (staging or prod).
# Usage:
#   GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
#     ./scripts/gcp/deploy-env.sh --env staging --image <IMAGE_URI@sha256:HEX>
#   GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 \
#     ./scripts/gcp/deploy-env.sh --env prod --image <IMAGE_URI@sha256:HEX>

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_project
validate_user_agent

TARGET_ENV=""
IMAGE_URI=""
SETUP_UPTIME="true"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      TARGET_ENV="${2:?Missing value for --env}"
      shift 2
      ;;
    --image)
      IMAGE_URI="${2:?Missing value for --image}"
      shift 2
      ;;
    --skip-uptime)
      SETUP_UPTIME="false"
      shift
      ;;
    *)
      log_error "Unknown argument: $1"
      exit 1
      ;;
  esac
done

if [[ -z "${TARGET_ENV}" || -z "${IMAGE_URI}" ]]; then
  log_error "Usage: $0 --env <staging|prod> --image <IMAGE_URI@sha256:HEX>"
  exit 1
fi

validate_digest_uri "${IMAGE_URI}"
SERVICE_NAME="$(service_name_for_env "${TARGET_ENV}")"
RUNTIME_SA="$(sa_email "${GCP_RUNTIME_SA_NAME}")"

BINAUTHZ_FLAG="--clear-binary-authorization"
if [[ "${TARGET_ENV}" == "prod" ]]; then
  BINAUTHZ_FLAG="--binary-authorization=default"
fi

log_info "Deploying ${SERVICE_NAME} (${TARGET_ENV}) from immutable digest ${IMAGE_URI}..."
gcloud run deploy "${SERVICE_NAME}" \
  --project="${GCP_PROJECT_ID}" \
  --region="${GCP_REGION}" \
  --image="${IMAGE_URI}" \
  --service-account="${RUNTIME_SA}" \
  --port=8080 \
  --no-invoker-iam-check \
  --max-instances=1 \
  --min-instances=0 \
  --concurrency=100 \
  --timeout=3600 \
  --cpu=1 \
  --memory=512Mi \
  --startup-probe="httpGet.path=/health,httpGet.port=8080,initialDelaySeconds=2,periodSeconds=5,timeoutSeconds=3,failureThreshold=5" \
  --liveness-probe="httpGet.path=/health,httpGet.port=8080,initialDelaySeconds=10,periodSeconds=30,timeoutSeconds=5,failureThreshold=3" \
  --set-secrets="${GCP_ACCESS_CODE_MOUNT_PATH}=${GCP_ACCESS_CODE_SECRET}:latest" \
  --set-env-vars="^|^WIKI_CHASE_WIKI_USER_AGENT=${WIKI_CHASE_WIKI_USER_AGENT}|WIKI_CHASE_ACCESS_CODE_FILE=${GCP_ACCESS_CODE_MOUNT_PATH}" \
  --update-labels="app=wiki-chase-game,env=${TARGET_ENV},managed-by=gcp-cicd" \
  "${BINAUTHZ_FLAG}" \
  --quiet >&2

SERVICE_URL="$(
  gcloud run services describe "${SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" \
    --region="${GCP_REGION}" \
    --format="value(status.url)" \
    --quiet
)"
LATEST_REVISION="$(
  gcloud run services describe "${SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" \
    --region="${GCP_REGION}" \
    --format="value(status.latestReadyRevisionName)" \
    --quiet
)"

log_info "Deployed ${SERVICE_NAME}: url=${SERVICE_URL} revision=${LATEST_REVISION}"

# Ensure Cloud Monitoring HTTPS uptime check exists for production
if [[ "${TARGET_ENV}" == "prod" && "${SETUP_UPTIME}" == "true" ]]; then
  UPTIME_DISPLAY_NAME="${SERVICE_NAME}-health-uptime"
  SERVICE_HOST="${SERVICE_URL#https://}"
  SERVICE_HOST="${SERVICE_HOST%%/*}"
  EXISTING_UPTIME="$(
    gcloud monitoring uptime list-configs \
      --project="${GCP_PROJECT_ID}" \
      --filter="displayName=${UPTIME_DISPLAY_NAME}" \
      --format="value(name)" \
      --limit=5 \
      --quiet || true
  )"
  if [[ -n "${EXISTING_UPTIME}" ]]; then
    log_info "Cloud Monitoring uptime check already exists: ${UPTIME_DISPLAY_NAME}"
  else
    log_info "Creating Cloud Monitoring HTTPS uptime check for https://${SERVICE_HOST}/health..."
    gcloud monitoring uptime create "${UPTIME_DISPLAY_NAME}" \
      --project="${GCP_PROJECT_ID}" \
      --resource-type=uptime-url \
      --resource-labels="host=${SERVICE_HOST},project_id=${GCP_PROJECT_ID}" \
      --protocol=https \
      --path=/health \
      --port=443 \
      --request-method=get \
      --validate-ssl=true \
      --status-codes=200 \
      --matcher-type=contains-string \
      --matcher-content='"status":"ok"' \
      --period=15 \
      --timeout=10 \
      --user-labels="app=wiki-chase-game,env=prod" \
      --quiet >/dev/null
    log_info "Created uptime check: ${UPTIME_DISPLAY_NAME}"
  fi
fi

# Print deployed service URL to stdout for caller capture
printf '%s\n' "${SERVICE_URL}"
