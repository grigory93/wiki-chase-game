#!/usr/bin/env bash
# Shared configuration, validation, and secret-scanning helpers for GCP scripts.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

GCP_PROJECT_ID="${GCP_PROJECT_ID:-}"
GCP_REGION="${GCP_REGION:-us-central1}"
GCP_AR_REPO="${GCP_AR_REPO:-wiki-chase}"
GCP_IMAGE_NAME="${GCP_IMAGE_NAME:-wiki-chase-game}"
GCP_RUNTIME_SA_NAME="${GCP_RUNTIME_SA_NAME:-wiki-chase-runtime}"
GCP_BUILDER_SA_NAME="${GCP_BUILDER_SA_NAME:-wiki-chase-builder}"
GCP_DEPLOYER_SA_NAME="${GCP_DEPLOYER_SA_NAME:-wiki-chase-deployer}"
GCP_GITHUB_REPO="${GCP_GITHUB_REPO:-grigory93/wiki-chase-game}"
GCP_WIF_POOL="${GCP_WIF_POOL:-github-pool}"
GCP_WIF_PROVIDER="${GCP_WIF_PROVIDER:-github-provider}"
GCP_ACCESS_CODE_SECRET="${GCP_ACCESS_CODE_SECRET:-wiki-chase-access-code}"
GCP_ACCESS_CODE_MOUNT_PATH="${GCP_ACCESS_CODE_MOUNT_PATH:-/run/secrets/access-code/code}"
WIKI_CHASE_WIKI_USER_AGENT="${WIKI_CHASE_WIKI_USER_AGENT:-WikiChase/0.1 (https://github.com/grigory93/wiki-chase-game)}"

log_info() {
  printf '[INFO] %s\n' "$*" >&2
}

log_warn() {
  printf '[WARN] %s\n' "$*" >&2
}

log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

require_cmd() {
  local cmd="$1"
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    log_error "Required command not found in PATH: ${cmd}"
    exit 1
  fi
}

require_project() {
  if [[ -z "${GCP_PROJECT_ID}" ]]; then
    log_error "GCP_PROJECT_ID must be set (e.g., export GCP_PROJECT_ID=wiki-2-teams-game)."
    exit 1
  fi
}

sa_email() {
  local name="$1"
  printf '%s@%s.iam.gserviceaccount.com' "${name}" "${GCP_PROJECT_ID}"
}

cb_source_bucket() {
  printf '%s-cb-source' "${GCP_PROJECT_ID}"
}

service_name_for_env() {
  local env="$1"
  if [[ -n "${GCP_SERVICE_NAME:-}" ]]; then
    printf '%s' "${GCP_SERVICE_NAME}"
    return
  fi
  case "${env}" in
    staging) printf 'wiki-chase-game-staging' ;;
    prod)    printf 'wiki-chase-game' ;;
    *)
      log_error "Invalid environment '${env}'. Expected 'staging' or 'prod'."
      exit 1
      ;;
  esac
}

validate_user_agent() {
  if [[ -z "${WIKI_CHASE_WIKI_USER_AGENT}" ]]; then
    log_error "WIKI_CHASE_WIKI_USER_AGENT must be set per Wikimedia User-Agent policy."
    exit 1
  fi
  if [[ "${WIKI_CHASE_WIKI_USER_AGENT}" == *"example.com"* ]]; then
    log_error "WIKI_CHASE_WIKI_USER_AGENT must not contain placeholder 'example.com'."
    exit 1
  fi
}

validate_digest_uri() {
  local image_uri="$1"
  if [[ ! "${image_uri}" =~ ^.+@sha256:[0-9a-f]{64}$ ]]; then
    log_error "Image URI must reference an immutable @sha256:<64-hex> digest, got: ${image_uri}"
    exit 1
  fi
}

scan_for_secrets() {
  log_info "Running pre-flight secret scan on ${REPO_ROOT}..."
  local forbidden_files
  forbidden_files="$(
    find "${REPO_ROOT}" \
      \( \
        -path "${REPO_ROOT}/.git" \
        -o -path "${REPO_ROOT}/.venv" \
        -o -path "${REPO_ROOT}/.agents" \
        -o -path "${REPO_ROOT}/.pytest_cache" \
        -o -path "${REPO_ROOT}/.ruff_cache" \
        -o -path "${REPO_ROOT}/.mypy_cache" \
        -o -name '__pycache__' \
        -o -name '.terraform' \
      \) -prune -o \
      \( \
        -name '.env' \
        -o \( -name '.env.*' ! -name '.env.example' \) \
        -o \( -name '*.env' ! -name '.env.example' \) \
        -o -name '.envrc' \
        -o -name '*.tfstate' \
        -o -name '*.tfstate.*' \
        -o -name 'tfplan' \
        -o -name '*.tfplan' \
        -o -name 'tfdestroy' \
        -o -name '*.tfvars' \
        -o -name '*.tfvars.json' \
        -o -name '.terraformrc' \
        -o -name 'terraform.rc' \
        -o -name 'crash.log' \
        -o -name 'crash.*.log' \
        -o -name '*.pem' \
        -o -name '*.key' \
        -o -name '*credentials*.json' \
        -o -name '*service-account*.json' \
      \) -print
  )"
  if [[ -n "${forbidden_files}" ]]; then
    log_error "Forbidden secret, key, or Terraform state/plan file(s) detected:"
    printf '%s\n' "${forbidden_files}" >&2
    exit 1
  fi

  local raw_matches grep_rc redacted
  set +e
  raw_matches="$(
    LC_ALL=C grep -rnaE \
      --exclude-dir=.git \
      --exclude-dir=.venv \
      --exclude-dir=.agents \
      --exclude-dir=.pytest_cache \
      --exclude-dir=.ruff_cache \
      --exclude-dir=.mypy_cache \
      --exclude-dir=__pycache__ \
      --exclude-dir=.terraform \
      --exclude=uv.lock \
      --exclude=skills-lock.json \
      '("type"[[:space:]]*:[[:space:]]*"(service[_]account|authorized[_]user)"|BEGIN [A-Z0-9 ]*PRIVATE KEY|AIza[0-9A-Za-z_-]{35}|ya29\.[0-9A-Za-z_-]{20,}|gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{20,})' \
      "${REPO_ROOT}"
  )"
  grep_rc=$?
  set -e
  if [[ "${grep_rc}" -ge 2 ]]; then
    log_error "Secret scanner grep failed with exit code ${grep_rc} (failing closed)."
    exit 1
  fi
  if [[ "${grep_rc}" -eq 0 || -n "${raw_matches}" ]]; then
    redacted="$(printf '%s\n' "${raw_matches}" | LC_ALL=C sed -E 's/^([^:]+:[0-9]+):.*$/\1/')"
    log_error "Potential hardcoded secret(s) detected (file:line only, values redacted):"
    printf '%s\n' "${redacted}" >&2
    exit 1
  fi
  log_info "Secret scan clean."
}
