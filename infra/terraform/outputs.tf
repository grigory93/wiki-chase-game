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
