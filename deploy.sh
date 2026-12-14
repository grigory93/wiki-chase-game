#!/usr/bin/env bash
# Top-level deployment entrypoint for Wiki Chase on Google Cloud Run.
# Wraps the verified Cloud Build -> immutable @sha256 digest -> Cloud Run -> smoke test pipeline.
#
# Usage:
#   # Full verified build + deploy to staging (or prod):
#   GCP_PROJECT_ID=wiki-2-teams-game ./deploy.sh --env staging
#   GCP_PROJECT_ID=wiki-2-teams-game ./deploy.sh --env prod
#
#   # Instant rollback (defaults to prod; pass --env staging for staging):
#   GCP_PROJECT_ID=wiki-2-teams-game ./deploy.sh --rollback <REVISION_NAME>
#   GCP_PROJECT_ID=wiki-2-teams-game ./deploy.sh --env staging --rollback <REVISION_NAME>

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GCP_SCRIPTS="${ROOT_DIR}/scripts/gcp"

TARGET_ENV="prod"
ROLLBACK_MODE="false"
ROLLBACK_REVISION=""
IMAGE_TAG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      TARGET_ENV="${2:?Missing value for --env (staging|prod)}"
      shift 2
      ;;
    --tag)
      IMAGE_TAG="${2:?Missing value for --tag}"
      shift 2
      ;;
    --rollback)
      ROLLBACK_MODE="true"
      if [[ $# -ge 2 && "${2}" != --* ]]; then
        ROLLBACK_REVISION="$2"
        shift 2
      else
        shift
      fi
      ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "${ROLLBACK_MODE}" == "true" ]]; then
  ARGS=(--env "${TARGET_ENV}")
  if [[ -n "${ROLLBACK_REVISION}" ]]; then
    ARGS+=(--revision "${ROLLBACK_REVISION}")
  fi
  exec "${GCP_SCRIPTS}/rollback.sh" "${ARGS[@]}"
fi

BUILD_ARGS=()
if [[ -n "${IMAGE_TAG}" ]]; then
  BUILD_ARGS+=(--tag "${IMAGE_TAG}")
fi

DIGEST_URI="$("${GCP_SCRIPTS}/build.sh" "${BUILD_ARGS[@]}")"
SERVICE_URL="$("${GCP_SCRIPTS}/deploy-env.sh" --env "${TARGET_ENV}" --image "${DIGEST_URI}")"
if [[ -z "${WIKI_CHASE_ACCESS_CODE:-}" && -n "${GCP_PROJECT_ID:-}" ]]; then
  WIKI_CHASE_ACCESS_CODE="$(
    gcloud secrets versions access latest \
      --secret="${GCP_ACCESS_CODE_SECRET:-wiki-chase-access-code}" \
      --project="${GCP_PROJECT_ID}" \
      --quiet 2>/dev/null || true
  )"
  export WIKI_CHASE_ACCESS_CODE
fi
"${GCP_SCRIPTS}/smoke-test.sh" "${SERVICE_URL}"

printf '\nDeployment succeeded (%s): %s\n' "${TARGET_ENV}" "${SERVICE_URL}"
