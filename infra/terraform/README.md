# Wiki Chase — Terraform IaC (GCP)

Production-grade Terraform configuration mirroring the GCP infrastructure bootstrapped by `scripts/gcp/bootstrap.sh` and extending observability with the full Cloud Run PromQL SRE alerting suite (`cloud-run-alert-configuration`).

## Prerequisites

1. Install Terraform `>= 1.6.0` and `tflint`.
2. Authenticate ADC: `gcloud auth application-default login`.
3. Create a versioned GCS remote state bucket (never commit local `.tfstate` files):
   ```bash
   gcloud storage buckets create gs://tf-state-wiki-2-teams-game \
     --project=wiki-2-teams-game \
     --location=us-central1 \
     --uniform-bucket-level-access \
     --public-access-prevention \
     --quiet
   gcloud storage buckets update gs://tf-state-wiki-2-teams-game \
     --versioning \
     --project=wiki-2-teams-game \
     --quiet
   ```

## Execution Protocol

```bash
cd infra/terraform

# 1. Initialize remote GCS backend and lock provider versions
terraform init -backend-config="bucket=tf-state-wiki-2-teams-game"

# 2. Validate HCL syntax and Google provider rules
terraform validate
tflint --recursive

# 3. Generate a speculative plan (review all actions before applying)
terraform plan \
  -var="image_digest_uri=us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase/wiki-chase-game@sha256:<DIGEST>" \
  -out=tfplan

# 4. Apply only after explicit human review of tfplan
terraform apply tfplan
```

> **Note when migrating from `scripts/gcp/bootstrap.sh`:** Because `main.tf` intentionally uses additive `google_project_iam_member` bindings (never authoritative `google_project_iam_policy`), run `./scripts/gcp/bootstrap.sh` once (or `gcloud projects remove-iam-policy-binding wiki-2-teams-game --member="serviceAccount:wiki-chase-deployer@wiki-2-teams-game.iam.gserviceaccount.com" --role="roles/run.admin" --condition=None`) to remove any pre-existing unmanaged project-level `roles/run.admin` binding, and `terraform import` existing resources before `terraform apply` to avoid duplicate Cloud Monitoring alert policies.

## Customizable Alerting & FinOps Budget Defaults

All thresholds in `monitoring.tf` are exposed via `variables.tf` (`cloud_run_services` monitoring both `wiki-chase-game` and `wiki-chase-game-staging` by default, `availability_slo_target = 0.999`, `latency_p95_threshold_ms = 500`, `latency_p99_threshold_ms = 1000`, `saturation_warning_ratio = 0.80`, `saturation_critical_ratio = 0.95`, `memory_saturation_ratio = 0.90`, `cpu_saturation_ratio = 0.85`, `client_error_4xx_ratio = 0.10`, `traffic_surge_multiplier = 3.0`, `billable_time_surge_multiplier = 3.0`, `notification_channels = []`, `alert_notification_email = ""`, `billing_account_id = ""`, `monthly_budget_usd = 25`) and can be overridden via `-var` or a git-ignored `.tfvars` file:

```bash
terraform plan \
  -var="image_digest_uri=us-central1-docker.pkg.dev/wiki-2-teams-game/wiki-chase/wiki-chase-game@sha256:<DIGEST>" \
  -var="alert_notification_email=ops@example.com" \
  -var="billing_account_id=012345-6789AB-CDEF01" \
  -var="monthly_budget_usd=25" \
  -out=tfplan
```

## Teardown

Always inspect a speculative destroy plan before destroying resources:

```bash
terraform plan -destroy -var="image_digest_uri=..." -out=tfdestroy
terraform apply tfdestroy
```
