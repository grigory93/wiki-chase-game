#!/usr/bin/env bash
# Verified Cloud Build container build + immutable digest resolution + SPDX 2.3 SBOM export.
# Usage:
#   GCP_PROJECT_ID=wiki-2-teams-game GCP_REGION=us-central1 ./scripts/gcp/build.sh [--tag <TAG>] [--output-file <PATH>]

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_project

IMAGE_TAG=""
OUTPUT_FILE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag)
      IMAGE_TAG="${2:?Missing value for --tag}"
      shift 2
      ;;
    --output-file)
      OUTPUT_FILE="${2:?Missing value for --output-file}"
      shift 2
      ;;
    *)
      log_error "Unknown argument: $1"
      exit 1
      ;;
  esac
done

if [[ -z "${IMAGE_TAG}" ]]; then
  if git -C "${REPO_ROOT}" rev-parse --short HEAD >/dev/null 2>&1; then
    IMAGE_TAG="$(git -C "${REPO_ROOT}" rev-parse --short HEAD)"
  else
    IMAGE_TAG="$(date -u +%Y%m%d%H%M%S)"
  fi
fi

# Mandatory pre-flight secret scan before uploading source to Cloud Build
scan_for_secrets

BUILDER_SA="$(sa_email "${GCP_BUILDER_SA_NAME}")"
SOURCE_BUCKET="$(cb_source_bucket)"
IMAGE_TAGGED_URI="${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT_ID}/${GCP_AR_REPO}/${GCP_IMAGE_NAME}:${IMAGE_TAG}"

log_info "Submitting verified Cloud Build for ${IMAGE_TAGGED_URI}..."
gcloud builds submit "${REPO_ROOT}" \
  --config="${REPO_ROOT}/cloudbuild.yaml" \
  --project="${GCP_PROJECT_ID}" \
  --region="${GCP_REGION}" \
  --service-account="projects/${GCP_PROJECT_ID}/serviceAccounts/${BUILDER_SA}" \
  --gcs-source-staging-dir="gs://${SOURCE_BUCKET}/source" \
  --substitutions="_REGION=${GCP_REGION},_AR_REPO=${GCP_AR_REPO},_IMAGE_NAME=${GCP_IMAGE_NAME},_IMAGE_TAG=${IMAGE_TAG}" \
  --quiet >&2

log_info "Resolving immutable SHA-256 digest from Artifact Registry..."
DIGEST_URI="$(
  gcloud artifacts docker images describe "${IMAGE_TAGGED_URI}" \
    --project="${GCP_PROJECT_ID}" \
    --format="value(image_summary.fully_qualified_digest)" \
    --quiet
)"
validate_digest_uri "${DIGEST_URI}"
log_info "Resolved verified image digest: ${DIGEST_URI}"

log_info "Exporting SPDX 2.3 SBOM via Artifact Analysis..."
SBOM_EXPORTED=false
for attempt in 1 2 3 4 5; do
  if gcloud artifacts sbom export \
    --uri="${DIGEST_URI}" \
    --project="${GCP_PROJECT_ID}" \
    --quiet >&2; then
    SBOM_EXPORTED=true
    break
  fi
  log_warn "SBOM export attempt ${attempt}/5 still initializing; retrying in 4s..."
  sleep 4
done
if [[ "${SBOM_EXPORTED}" != "true" ]]; then
  log_warn "SBOM export did not complete immediately (Artifact Analysis discovery may still be running)."
fi

if [[ -n "${OUTPUT_FILE}" ]]; then
  printf '%s\n' "${DIGEST_URI}" > "${OUTPUT_FILE}"
fi

# Print the immutable digest URI to stdout for caller capture
printf '%s\n' "${DIGEST_URI}"
