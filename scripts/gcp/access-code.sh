#!/usr/bin/env bash
# Manage the Wiki Chase access passcode stored in GCP Secret Manager.
# Usage:
#   GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh show
#   GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh set "<new-passphrase>"
#   GCP_PROJECT_ID=wiki-2-teams-game ./scripts/gcp/access-code.sh rotate

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_cmd python3
require_project

ACTION="${1:-show}"

print_access_info() {
  local code="$1"
  local encoded
  encoded="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "${code}")"

  local prod_url staging_url
  prod_url="$(
    gcloud run services describe "wiki-chase-game" \
      --project="${GCP_PROJECT_ID}" \
      --region="${GCP_REGION}" \
      --format="value(status.url)" \
      --quiet 2>/dev/null || true
  )"
  staging_url="$(
    gcloud run services describe "wiki-chase-game-staging" \
      --project="${GCP_PROJECT_ID}" \
      --region="${GCP_REGION}" \
      --format="value(status.url)" \
      --quiet 2>/dev/null || true
  )"

  printf '\nSecret:   projects/%s/secrets/%s\n' "${GCP_PROJECT_ID}" "${GCP_ACCESS_CODE_SECRET}"
  printf 'Passcode: %s\n' "${code}"
  if [[ -n "${prod_url}" ]]; then
    printf 'Prod unlock link:    %s/#code=%s\n' "${prod_url}" "${encoded}"
  fi
  if [[ -n "${staging_url}" ]]; then
    printf 'Staging unlock link: %s/#code=%s\n' "${staging_url}" "${encoded}"
  fi
  printf '\nNote: /#code=... fragment links never transmit the passcode in HTTP URLs or GFE logs.\n'
  printf 'Cloud Run secret volume mounts refresh automatically; rotating invalidates all prior host cookies.\n'
}

case "${ACTION}" in
  show)
    CURRENT_CODE="$(
      gcloud secrets versions access latest \
        --secret="${GCP_ACCESS_CODE_SECRET}" \
        --project="${GCP_PROJECT_ID}" \
        --quiet
    )"
    print_access_info "${CURRENT_CODE}"
    ;;

  set)
    NEW_CODE="${2:?Usage: $0 set \"<passphrase>\"}"
    NEW_CODE="$(printf '%s' "${NEW_CODE}" | tr -d '\r\n')"
    if [[ "${#NEW_CODE}" -lt 8 ]]; then
      log_error "Passcode must be at least 8 characters long."
      exit 1
    fi
    log_info "Adding new version to secret '${GCP_ACCESS_CODE_SECRET}'..."
    printf '%s' "${NEW_CODE}" | gcloud secrets versions add "${GCP_ACCESS_CODE_SECRET}" \
      --data-file=- \
      --project="${GCP_PROJECT_ID}" \
      --quiet >/dev/null
    print_access_info "${NEW_CODE}"
    ;;

  rotate)
    NEW_CODE="$(python3 -c 'import secrets; print(secrets.token_urlsafe(15))')"
    log_info "Rotating secret '${GCP_ACCESS_CODE_SECRET}' to a new random passcode..."
    printf '%s' "${NEW_CODE}" | gcloud secrets versions add "${GCP_ACCESS_CODE_SECRET}" \
      --data-file=- \
      --project="${GCP_PROJECT_ID}" \
      --quiet >/dev/null
    print_access_info "${NEW_CODE}"
    ;;

  -h|--help)
    sed -n '2,6p' "$0"
    ;;

  *)
    log_error "Unknown action '${ACTION}'. Expected: show | set <passphrase> | rotate"
    exit 1
    ;;
esac
