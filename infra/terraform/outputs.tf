output "artifact_registry_repository_id" {
  description = "Full Artifact Registry repository resource ID."
  value       = google_artifact_registry_repository.main.id
}

output "runtime_service_account_email" {
  description = "Cloud Run runtime service account email."
  value       = google_service_account.runtime.email
}

output "builder_service_account_email" {
  description = "Cloud Build execution service account email."
  value       = google_service_account.builder.email
}

output "deployer_service_account_email" {
  description = "GitHub Actions WIF deployer service account email."
  value       = google_service_account.deployer.email
}

output "github_wif_provider_name" {
  description = "Full Workload Identity Provider resource name for google-github-actions/auth."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "staging_service_url" {
  description = "Live URL of the staging Cloud Run service."
  value       = google_cloud_run_v2_service.staging.uri
}

output "prod_service_url" {
  description = "Live URL of the production Cloud Run service."
  value       = google_cloud_run_v2_service.prod.uri
}

output "alert_email_notification_channel" {
  description = "Optional Cloud Monitoring email notification channel resource name."
  value       = try(google_monitoring_notification_channel.email[0].name, null)
}

output "finops_billing_budget_name" {
  description = "Optional Cloud Billing monthly FinOps budget resource name."
  value       = try(google_billing_budget.project_finops[0].name, null)
}
