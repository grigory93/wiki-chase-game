#!/usr/bin/env bash
# Idempotent GCP project bootstrap for Wiki Chase CI/CD and Cloud Run.
# Provisions:
#   - Required GCP APIs
#   - Artifact Registry Docker repository + FinOps cleanup policy
#   - Dedicated Cloud Build source staging GCS bucket (uniform access, no public access, 7d lifecycle)
#   - Dedicated least-privilege service accounts (runtime, builder, deployer) — zero default Compute SA
#   - GitHub Actions keyless OIDC Workload Identity Pool & Provider
#   - Cloud Monitoring PromQL alerting policies

set -euo pipefail

# shellcheck source=scripts/gcp/common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_cmd gcloud
require_cmd python3
require_project

REQUIRED_APIS=(
  "run.googleapis.com"
  "cloudbuild.googleapis.com"
  "artifactregistry.googleapis.com"
  "iam.googleapis.com"
  "iamcredentials.googleapis.com"
  "sts.googleapis.com"
  "logging.googleapis.com"
  "monitoring.googleapis.com"
  "containeranalysis.googleapis.com"
  "containerscanning.googleapis.com"
  "binaryauthorization.googleapis.com"
  "secretmanager.googleapis.com"
  "storage.googleapis.com"
)

ensure_service_account() {
  local sa_name="$1"
  local display_name="$2"
  local email
  email="$(sa_email "${sa_name}")"
  if gcloud iam service-accounts describe "${email}" --project="${GCP_PROJECT_ID}" --quiet >/dev/null 2>&1; then
    log_info "Service account already exists: ${email}"
  else
    log_info "Creating service account: ${email}"
    gcloud iam service-accounts create "${sa_name}" \
      --display-name="${display_name}" \
      --project="${GCP_PROJECT_ID}" \
      --quiet
  fi
}

grant_project_role() {
  local member="$1"
  local role="$2"
  if [[ -n "${EXISTING_PROJECT_IAM:-}" ]] && grep -Fxq "${role}|${member}" <<< "${EXISTING_PROJECT_IAM}"; then
    log_info "IAM role already bound: ${role} -> ${member}"
    return 0
  fi
  gcloud projects add-iam-policy-binding "${GCP_PROJECT_ID}" \
    --member="${member}" \
    --role="${role}" \
    --condition=None \
    --quiet >/dev/null
}

log_info "Bootstrapping GCP project '${GCP_PROJECT_ID}' in region '${GCP_REGION}'..."

PROJECT_NUMBER="$(
  gcloud projects describe "${GCP_PROJECT_ID}" \
    --format="value(projectNumber)" \
    --quiet
)"
log_info "Resolved project number: ${PROJECT_NUMBER}"

log_info "Enabling required GCP APIs..."
gcloud services enable "${REQUIRED_APIS[@]}" \
  --project="${GCP_PROJECT_ID}" \
  --quiet

# 1. Artifact Registry Docker Repository + Cleanup Policy
if gcloud artifacts repositories describe "${GCP_AR_REPO}" \
  --location="${GCP_REGION}" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null 2>&1; then
  log_info "Artifact Registry repository already exists: ${GCP_AR_REPO} (${GCP_REGION})"
else
  log_info "Creating Artifact Registry Docker repository: ${GCP_AR_REPO} (${GCP_REGION})"
  gcloud artifacts repositories create "${GCP_AR_REPO}" \
    --repository-format=docker \
    --location="${GCP_REGION}" \
    --description="Wiki Chase container images" \
    --project="${GCP_PROJECT_ID}" \
    --quiet
fi

log_info "Applying Artifact Registry cleanup policy..."
gcloud artifacts repositories set-cleanup-policies "${GCP_AR_REPO}" \
  --location="${GCP_REGION}" \
  --policy="${REPO_ROOT}/infra/gcp/ar-cleanup-policy.json" \
  --project="${GCP_PROJECT_ID}" \
  --quiet

# 2. Dedicated Cloud Build Source Staging GCS Bucket (secure by default)
SOURCE_BUCKET="$(cb_source_bucket)"
if gcloud storage buckets describe "gs://${SOURCE_BUCKET}" --project="${GCP_PROJECT_ID}" --quiet >/dev/null 2>&1; then
  log_info "Cloud Build staging bucket already exists: gs://${SOURCE_BUCKET}"
else
  log_info "Creating Cloud Build staging bucket: gs://${SOURCE_BUCKET}"
  gcloud storage buckets create "gs://${SOURCE_BUCKET}" \
    --project="${GCP_PROJECT_ID}" \
    --location="${GCP_REGION}" \
    --uniform-bucket-level-access \
    --public-access-prevention \
    --quiet
fi

LIFECYCLE_FILE="$(mktemp)"
trap 'rm -f "${LIFECYCLE_FILE}"' EXIT
cat > "${LIFECYCLE_FILE}" <<'EOF'
{
  "lifecycle": {
    "rule": [
      {
        "action": {"type": "Delete"},
        "condition": {"age": 7}
      }
    ]
  }
}
EOF
gcloud storage buckets update "gs://${SOURCE_BUCKET}" \
  --lifecycle-file="${LIFECYCLE_FILE}" \
  --project="${GCP_PROJECT_ID}" \
  --quiet

# 3. Dedicated Least-Privilege Service Accounts (zero default Compute SA usage)
ensure_service_account "${GCP_RUNTIME_SA_NAME}" "Wiki Chase Cloud Run Runtime SA"
ensure_service_account "${GCP_BUILDER_SA_NAME}" "Wiki Chase Cloud Build Execution SA"
ensure_service_account "${GCP_DEPLOYER_SA_NAME}" "Wiki Chase GitHub Actions WIF Deployer SA"

RUNTIME_SA="$(sa_email "${GCP_RUNTIME_SA_NAME}")"
BUILDER_SA="$(sa_email "${GCP_BUILDER_SA_NAME}")"
DEPLOYER_SA="$(sa_email "${GCP_DEPLOYER_SA_NAME}")"

cloud_run_service_exists() {
  local svc_name="$1"
  local err_out
  if err_out="$(gcloud run services describe "${svc_name}" --region="${GCP_REGION}" --project="${GCP_PROJECT_ID}" --quiet 2>&1 >/dev/null)"; then
    return 0
  fi
  if grep -Eiq 'NOT_FOUND|Cannot find service|could not be found' <<< "${err_out}"; then
    return 1
  fi
  log_error "Failed checking Cloud Run service '${svc_name}': ${err_out}"
  exit 1
}

log_info "Configuring least-privilege IAM roles..."
EXISTING_PROJECT_IAM="$(
  gcloud projects get-iam-policy "${GCP_PROJECT_ID}" \
    --flatten="bindings[].members" \
    --filter="NOT bindings.condition:*" \
    --format="value[separator='|'](bindings.role,bindings.members)" \
    --quiet
)"
# Runtime SA: intentionally zero project-level roles (no DB/GCS access required for V1)

# Builder SA: push to Artifact Registry, write Cloud Build logs, read uploaded source archive
for role in \
  roles/artifactregistry.writer \
  roles/logging.logWriter \
  roles/serviceusage.serviceUsageConsumer; do
  grant_project_role "serviceAccount:${BUILDER_SA}" "${role}"
done
gcloud storage buckets add-iam-policy-binding "gs://${SOURCE_BUCKET}" \
  --member="serviceAccount:${BUILDER_SA}" \
  --role="roles/storage.objectViewer" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null

# Deployer SA (GitHub Actions WIF): submit builds, read images/SBOMs, view Cloud Run & logs
for role in \
  roles/cloudbuild.builds.editor \
  roles/run.viewer \
  roles/artifactregistry.reader \
  roles/containeranalysis.occurrences.viewer \
  roles/logging.viewer \
  roles/serviceusage.serviceUsageConsumer; do
  grant_project_role "serviceAccount:${DEPLOYER_SA}" "${role}"
done

STAGING_SERVICE="wiki-chase-game-staging"
PROD_SERVICE="wiki-chase-game"
if cloud_run_service_exists "${STAGING_SERVICE}" && cloud_run_service_exists "${PROD_SERVICE}"; then
  log_info "Scoping Cloud Run roles/run.admin strictly to ${STAGING_SERVICE} and ${PROD_SERVICE}..."
  for svc in "${STAGING_SERVICE}" "${PROD_SERVICE}"; do
    gcloud run services add-iam-policy-binding "${svc}" \
      --region="${GCP_REGION}" \
      --member="serviceAccount:${DEPLOYER_SA}" \
      --role="roles/run.admin" \
      --project="${GCP_PROJECT_ID}" \
      --quiet >/dev/null
  done
  if grep -Fxq "roles/run.admin|serviceAccount:${DEPLOYER_SA}" <<< "${EXISTING_PROJECT_IAM}"; then
    log_info "Revoking legacy project-wide roles/run.admin from ${DEPLOYER_SA}..."
    gcloud projects remove-iam-policy-binding "${GCP_PROJECT_ID}" \
      --member="serviceAccount:${DEPLOYER_SA}" \
      --role="roles/run.admin" \
      --condition=None \
      --quiet >/dev/null
  fi
else
  log_warn "Cloud Run services not yet created; granting temporary project-level roles/run.admin for initial deploy (re-run bootstrap.sh afterwards to scope down)."
  grant_project_role "serviceAccount:${DEPLOYER_SA}" "roles/run.admin"
fi
for bucket_role in \
  roles/storage.objectAdmin \
  roles/storage.legacyBucketReader; do
  gcloud storage buckets add-iam-policy-binding "gs://${SOURCE_BUCKET}" \
    --member="serviceAccount:${DEPLOYER_SA}" \
    --role="${bucket_role}" \
    --project="${GCP_PROJECT_ID}" \
    --quiet >/dev/null
done

# Allow Deployer SA to act strictly as Runtime SA (for Cloud Run) and Builder SA (for Cloud Build)
for target_sa in "${RUNTIME_SA}" "${BUILDER_SA}"; do
  gcloud iam service-accounts add-iam-policy-binding "${target_sa}" \
    --member="serviceAccount:${DEPLOYER_SA}" \
    --role="roles/iam.serviceAccountUser" \
    --project="${GCP_PROJECT_ID}" \
    --quiet >/dev/null
done

# 4. Keyless GitHub Actions OIDC Workload Identity Federation
if gcloud iam workload-identity-pools describe "${GCP_WIF_POOL}" \
  --location="global" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null 2>&1; then
  log_info "Workload Identity Pool already exists: ${GCP_WIF_POOL}"
else
  log_info "Creating Workload Identity Pool: ${GCP_WIF_POOL}"
  gcloud iam workload-identity-pools create "${GCP_WIF_POOL}" \
    --location="global" \
    --display-name="GitHub Actions Pool" \
    --description="Keyless OIDC federation for GitHub Actions CI/CD" \
    --project="${GCP_PROJECT_ID}" \
    --quiet
fi

WIF_ATTRIBUTE_MAPPING="google.subject=assertion.sub,attribute.actor=assertion.actor,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.workflow_ref=assertion.workflow_ref"
WIF_ATTRIBUTE_CONDITION="assertion.repository == '${GCP_GITHUB_REPO}' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v')) && assertion.workflow_ref.startsWith('${GCP_GITHUB_REPO}/.github/workflows/cd.yml@')"

if gcloud iam workload-identity-pools providers describe "${GCP_WIF_PROVIDER}" \
  --workload-identity-pool="${GCP_WIF_POOL}" \
  --location="global" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null 2>&1; then
  log_info "Updating Workload Identity OIDC Provider claims & condition: ${GCP_WIF_PROVIDER}"
  gcloud iam workload-identity-pools providers update-oidc "${GCP_WIF_PROVIDER}" \
    --workload-identity-pool="${GCP_WIF_POOL}" \
    --location="global" \
    --display-name="GitHub Actions OIDC" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="${WIF_ATTRIBUTE_MAPPING}" \
    --attribute-condition="${WIF_ATTRIBUTE_CONDITION}" \
    --project="${GCP_PROJECT_ID}" \
    --quiet
else
  log_info "Creating Workload Identity OIDC Provider: ${GCP_WIF_PROVIDER}"
  gcloud iam workload-identity-pools providers create-oidc "${GCP_WIF_PROVIDER}" \
    --workload-identity-pool="${GCP_WIF_POOL}" \
    --location="global" \
    --display-name="GitHub Actions OIDC" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="${WIF_ATTRIBUTE_MAPPING}" \
    --attribute-condition="${WIF_ATTRIBUTE_CONDITION}" \
    --project="${GCP_PROJECT_ID}" \
    --quiet
fi

WIF_PROVIDER_FULL="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${GCP_WIF_POOL}/providers/${GCP_WIF_PROVIDER}"
WIF_MEMBER="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${GCP_WIF_POOL}/attribute.repository/${GCP_GITHUB_REPO}"

log_info "Binding GitHub repository '${GCP_GITHUB_REPO}' to deployer SA via WIF..."
gcloud iam service-accounts add-iam-policy-binding "${DEPLOYER_SA}" \
  --member="${WIF_MEMBER}" \
  --role="roles/iam.workloadIdentityUser" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null

# 4b. Secret Manager Access Passcode (secret-scoped least-privilege IAM)
if gcloud secrets describe "${GCP_ACCESS_CODE_SECRET}" \
  --project="${GCP_PROJECT_ID}" \
  --quiet >/dev/null 2>&1; then
  log_info "Secret Manager secret already exists: ${GCP_ACCESS_CODE_SECRET}"
else
  log_info "Creating Secret Manager secret: ${GCP_ACCESS_CODE_SECRET}"
  gcloud secrets create "${GCP_ACCESS_CODE_SECRET}" \
    --replication-policy="automatic" \
    --labels="app=wiki-chase-game,managed-by=gcp-cicd" \
    --project="${GCP_PROJECT_ID}" \
    --quiet
fi

EXISTING_SECRET_VER="$(
  gcloud secrets versions list "${GCP_ACCESS_CODE_SECRET}" \
    --project="${GCP_PROJECT_ID}" \
    --filter="state=ENABLED" \
    --format="value(name)" \
    --limit=1 \
    --quiet || true
)"
if [[ -z "${EXISTING_SECRET_VER}" ]]; then
  log_info "Generating initial random passcode version for ${GCP_ACCESS_CODE_SECRET}..."
  python3 -c 'import secrets; print(secrets.token_urlsafe(15), end="")' | \
    gcloud secrets versions add "${GCP_ACCESS_CODE_SECRET}" \
      --data-file=- \
      --project="${GCP_PROJECT_ID}" \
      --quiet >/dev/null
fi

for secret_reader in "${RUNTIME_SA}" "${DEPLOYER_SA}"; do
  gcloud secrets add-iam-policy-binding "${GCP_ACCESS_CODE_SECRET}" \
    --member="serviceAccount:${secret_reader}" \
    --role="roles/secretmanager.secretAccessor" \
    --condition=None \
    --project="${GCP_PROJECT_ID}" \
    --quiet >/dev/null
done

# 5. Cloud Monitoring PromQL Alert Policies (idempotent create + non-destructive PATCH via Monitoring v3 API)
log_info "Provisioning Cloud Monitoring PromQL alert policies..."
gcloud auth print-access-token --quiet | python3 -c '
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

project_id, policies_path, channels_csv = sys.argv[1], sys.argv[2], sys.argv[3]
token = sys.stdin.read().strip()
if not token:
    print("[ERROR] Empty access token received from gcloud auth print-access-token.", file=sys.stderr)
    sys.exit(1)
channels = [c.strip() for c in channels_csv.split(",") if c.strip()]

base_url = f"https://monitoring.googleapis.com/v3/projects/{project_id}/alertPolicies"
headers = {
    "Authorization": f"Bearer {token}",
    "Content-Type": "application/json",
    "x-goog-user-project": project_id,
}

existing = {}
page_token = ""
while True:
    list_url = f"{base_url}?pageSize=100"
    if page_token:
        list_url += f"&pageToken={urllib.parse.quote(page_token)}"
    req = urllib.request.Request(list_url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    for policy in data.get("alertPolicies", []):
        disp = policy.get("displayName", "")
        res_name = policy.get("name", "")
        if disp and res_name:
            existing.setdefault(disp, []).append(res_name)
    page_token = data.get("nextPageToken", "")
    if not page_token:
        break

with open(policies_path, encoding="utf-8") as fh:
    raw_spec = json.load(fh)

if isinstance(raw_spec, dict):
    desired_policies = []
    for svc in raw_spec["services"]:
        for tpl in raw_spec["policyTemplates"]:
            rendered = (
                json.dumps(tpl)
                .replace("__SERVICE_NAME__", svc["name"])
                .replace("__ROLLBACK_ENV__", svc["env"])
            )
            desired_policies.append(json.loads(rendered))
else:
    desired_policies = raw_spec

for policy in desired_policies:
    name = policy["displayName"]
    base_payload = dict(policy)
    if channels:
        base_payload["notificationChannels"] = channels
    if name in existing:
        resource_names = existing[name]
        if len(resource_names) > 1:
            print(
                f"[WARN] Multiple alert policies share displayName {name!r} ({len(resource_names)}); updating all.",
                file=sys.stderr,
            )
        update_fields = [
            "conditions",
            "combiner",
            "enabled",
            "alertStrategy",
            "userLabels",
            "documentation",
        ]
        if channels:
            update_fields.append("notificationChannels")
        mask = ",".join(update_fields)
        for resource_name in resource_names:
            payload = dict(base_payload)
            payload["name"] = resource_name
            patch_url = f"https://monitoring.googleapis.com/v3/{resource_name}?updateMask={mask}"
            patch_req = urllib.request.Request(
                patch_url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="PATCH",
            )
            try:
                with urllib.request.urlopen(patch_req, timeout=30) as resp:
                    updated = json.load(resp)
                    updated_name = updated.get("displayName")
                    print(
                        f"[INFO] Updated alert policy: {updated_name} ({resource_name})",
                        file=sys.stderr,
                    )
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                print(
                    f"[ERROR] Failed updating alert policy {name}: HTTP {exc.code} {err_body}",
                    file=sys.stderr,
                )
                sys.exit(1)
        continue

    body = json.dumps(base_payload).encode("utf-8")
    create_req = urllib.request.Request(base_url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(create_req, timeout=30) as resp:
            created = json.load(resp)
            created_name = created.get("displayName")
            print(f"[INFO] Created alert policy: {created_name}", file=sys.stderr)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"[ERROR] Failed creating alert policy {name}: HTTP {exc.code} {err_body}", file=sys.stderr)
        sys.exit(1)
' "${GCP_PROJECT_ID}" "${REPO_ROOT}/infra/gcp/monitoring/alert-policies.json" "${GCP_ALERT_CHANNELS:-}"

cat <<EOF

Bootstrap complete for project: ${GCP_PROJECT_ID}
  Project Number:    ${PROJECT_NUMBER}
  Region:            ${GCP_REGION}
  Artifact Registry: ${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT_ID}/${GCP_AR_REPO}
  Staging Bucket:    gs://${SOURCE_BUCKET}
  Runtime SA:        ${RUNTIME_SA}
  Builder SA:        ${BUILDER_SA}
  Deployer SA:       ${DEPLOYER_SA}
  WIF Provider:      ${WIF_PROVIDER_FULL}
EOF
