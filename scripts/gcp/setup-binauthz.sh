#!/usr/bin/env bash
# Configure Binary Authorization production policy (ENFORCED_BLOCK_AND_AUDIT_LOG).
# Prerequisite: At least one verified Cloud Build image build must have completed so that
# Google Cloud Build has auto-created projects/<PROJECT_ID>/attestors/built-by-cloud-build.

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_project

ATTESTOR="projects/${GCP_PROJECT_ID}/attestors/built-by-cloud-build"
log_info "Verifying Cloud Build attestor exists: ${ATTESTOR}"
if ! gcloud container binauthz attestors describe "${ATTESTOR}" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null 2>&1; then
  log_error "Attestor '${ATTESTOR}' not found. Run ./scripts/gcp/build.sh first so Cloud Build creates it."
  exit 1
fi

BACKUP_PATH="/tmp/binauthz-policy-backup-${GCP_PROJECT_ID}.yaml"
log_info "Backing up existing Binary Authorization policy to ${BACKUP_PATH}..."
gcloud container binauthz policy export \
  --project="${GCP_PROJECT_ID}" \
  --quiet > "${BACKUP_PATH}"

RENDERED_DIR="$(mktemp -d)"
trap 'rm -rf "${RENDERED_DIR}"' EXIT
RENDERED_POLICY="${RENDERED_DIR}/policy.yaml"
sed "s|wiki-2-teams-game|${GCP_PROJECT_ID}|g" \
  "${REPO_ROOT}/infra/gcp/binauthz-policy.yaml" > "${RENDERED_POLICY}"

log_info "Importing Binary Authorization production policy (ENFORCED_BLOCK_AND_AUDIT_LOG)..."
gcloud container binauthz policy import "${RENDERED_POLICY}" \
  --strict-validation \
  --project="${GCP_PROJECT_ID}" \
  --quiet

log_info "Binary Authorization policy active for project '${GCP_PROJECT_ID}'."
