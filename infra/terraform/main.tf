locals {
  required_apis = toset([
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "containeranalysis.googleapis.com",
    "containerscanning.googleapis.com",
    "binaryauthorization.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
  ])

  builder_roles = toset([
    "roles/artifactregistry.writer",
    "roles/logging.logWriter",
    "roles/serviceusage.serviceUsageConsumer",
  ])

  deployer_roles = toset([
    "roles/cloudbuild.builds.editor",
    "roles/run.viewer",
    "roles/artifactregistry.reader",
    "roles/containeranalysis.occurrences.viewer",
    "roles/logging.viewer",
    "roles/serviceusage.serviceUsageConsumer",
  ])
}

data "google_project" "main" {
  project_id = var.project_id
}

# 1. Enable Required GCP APIs
resource "google_project_service" "main" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# 2. Regional Artifact Registry Docker Repository + FinOps Cleanup Policies
resource "google_artifact_registry_repository" "main" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repo
  description   = "Wiki Chase container images"
  format        = "DOCKER"

  cleanup_policies {
    id     = "delete-untagged-images"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "604800s"
    }
  }

  cleanup_policies {
    id     = "delete-stale-tagged-images"
    action = "DELETE"
    condition {
      tag_state  = "TAGGED"
      older_than = "2592000s"
    }
  }

  cleanup_policies {
    id     = "keep-latest-10-versions"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  depends_on = [google_project_service.main["artifactregistry.googleapis.com"]]
}

# 3. Secure-by-Default Cloud Build Source Staging GCS Bucket
resource "google_storage_bucket" "cloudbuild_source" {
  project                     = var.project_id
  name                        = "${var.project_id}-cb-source"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age = 7
    }
  }

  depends_on = [google_project_service.main["storage.googleapis.com"]]
}

# 4. Dedicated Least-Privilege Service Accounts (Zero Default Compute SA, Zero JSON Keys)
resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = "wiki-chase-runtime"
  display_name = "Wiki Chase Cloud Run Runtime SA"
  depends_on   = [google_project_service.main["iam.googleapis.com"]]
}

resource "google_service_account" "builder" {
  project      = var.project_id
  account_id   = "wiki-chase-builder"
  display_name = "Wiki Chase Cloud Build Execution SA"
  depends_on   = [google_project_service.main["iam.googleapis.com"]]
}

resource "google_service_account" "deployer" {
  project      = var.project_id
  account_id   = "wiki-chase-deployer"
  display_name = "Wiki Chase GitHub Actions WIF Deployer SA"
  depends_on   = [google_project_service.main["iam.googleapis.com"]]
}

# Additive least-privilege IAM bindings (never use authoritative google_project_iam_policy)
resource "google_project_iam_member" "builder" {
  for_each = local.builder_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.builder.email}"
}

resource "google_storage_bucket_iam_member" "builder_source_viewer" {
  bucket = google_storage_bucket.cloudbuild_source.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.builder.email}"
}

resource "google_project_iam_member" "deployer" {
  for_each = local.deployer_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_storage_bucket_iam_member" "deployer_source_admin" {
  bucket = google_storage_bucket.cloudbuild_source.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_storage_bucket_iam_member" "deployer_source_bucket_reader" {
  bucket = google_storage_bucket.cloudbuild_source.name
  role   = "roles/storage.legacyBucketReader"
  member = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_service_account_iam_member" "deployer_act_as_runtime" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_service_account_iam_member" "deployer_act_as_builder" {
  service_account_id = google_service_account.builder.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

# 5. Keyless GitHub Actions OIDC Workload Identity Federation
resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github-pool"
  display_name              = "GitHub Actions Pool"
  description               = "Keyless OIDC federation for GitHub Actions CI/CD"
  depends_on                = [google_project_service.main["iam.googleapis.com"]]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-provider"
  display_name                       = "GitHub Actions OIDC"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"         = "assertion.sub"
    "attribute.actor"        = "assertion.actor"
    "attribute.repository"   = "assertion.repository"
    "attribute.ref"          = "assertion.ref"
    "attribute.workflow_ref" = "assertion.workflow_ref"
  }

  attribute_condition = "assertion.repository == '${var.github_repository}' && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/tags/v')) && assertion.workflow_ref.startsWith('${var.github_repository}/.github/workflows/cd.yml@')"
}

resource "google_service_account_iam_member" "github_wif_deployer" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.main.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.github.workload_identity_pool_id}/attribute.repository/${var.github_repository}"
}

# 5b. Secret Manager Access Passcode (secret-scoped least-privilege IAM)
resource "google_secret_manager_secret" "access_code" {
  project   = var.project_id
  secret_id = "wiki-chase-access-code"

  labels = {
    app        = "wiki-chase-game"
    managed-by = "terraform"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.main["secretmanager.googleapis.com"]]
}

resource "google_secret_manager_secret_iam_member" "runtime_access_code" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.access_code.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "deployer_access_code" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.access_code.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.deployer.email}"
}

# 6. Binary Authorization Production Policy (requires prior verified Cloud Build attestor)
resource "google_binary_authorization_policy" "main" {
  count                         = var.enable_binary_authorization_policy ? 1 : 0
  project                       = var.project_id
  global_policy_evaluation_mode = "ENABLE"

  default_admission_rule {
    evaluation_mode  = "REQUIRE_ATTESTATION"
    enforcement_mode = var.binauthz_enforcement_mode
    require_attestations_by = [
      "projects/${var.project_id}/attestors/built-by-cloud-build"
    ]
  }

  depends_on = [google_project_service.main["binaryauthorization.googleapis.com"]]
}

# 7. Cloud Run Services (Staging unblocked; Production enforced by Binary Authorization)
resource "google_cloud_run_v2_service" "staging" {
  project              = var.project_id
  name                 = "wiki-chase-game-staging"
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_ALL"
  invoker_iam_disabled = true

  labels = {
    app        = "wiki-chase-game"
    env        = "staging"
    managed-by = "terraform"
  }

  template {
    service_account                  = google_service_account.runtime.email
    timeout                          = "3600s"
    max_instance_request_concurrency = 100

    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = var.image_digest_uri

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      env {
        name  = "WIKI_CHASE_WIKI_USER_AGENT"
        value = var.wiki_user_agent
      }

      env {
        name  = "WIKI_CHASE_ACCESS_CODE_FILE"
        value = "/run/secrets/access-code/code"
      }

      volume_mounts {
        name       = "access-code"
        mount_path = "/run/secrets/access-code"
      }

      startup_probe {
        initial_delay_seconds = 2
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 5
        http_get {
          path = "/health"
          port = 8080
        }
      }

      liveness_probe {
        initial_delay_seconds = 10
        timeout_seconds       = 5
        period_seconds        = 30
        failure_threshold     = 3
        http_get {
          path = "/health"
          port = 8080
        }
      }
    }

    volumes {
      name = "access-code"
      secret {
        secret = google_secret_manager_secret.access_code.secret_id
        items {
          version = "latest"
          path    = "code"
        }
      }
    }
  }

  depends_on = [google_project_service.main["run.googleapis.com"]]
}

resource "google_cloud_run_v2_service" "prod" {
  project              = var.project_id
  name                 = "wiki-chase-game"
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_ALL"
  invoker_iam_disabled = true

  labels = {
    app        = "wiki-chase-game"
    env        = "prod"
    managed-by = "terraform"
  }

  binary_authorization {
    use_default = true
  }

  template {
    service_account                  = google_service_account.runtime.email
    timeout                          = "3600s"
    max_instance_request_concurrency = 100

    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = var.image_digest_uri

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      env {
        name  = "WIKI_CHASE_WIKI_USER_AGENT"
        value = var.wiki_user_agent
      }

      env {
        name  = "WIKI_CHASE_ACCESS_CODE_FILE"
        value = "/run/secrets/access-code/code"
      }

      volume_mounts {
        name       = "access-code"
        mount_path = "/run/secrets/access-code"
      }

      startup_probe {
        initial_delay_seconds = 2
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 5
        http_get {
          path = "/health"
          port = 8080
        }
      }

      liveness_probe {
        initial_delay_seconds = 10
        timeout_seconds       = 5
        period_seconds        = 30
        failure_threshold     = 3
        http_get {
          path = "/health"
          port = 8080
        }
      }
    }

    volumes {
      name = "access-code"
      secret {
        secret = google_secret_manager_secret.access_code.secret_id
        items {
          version = "latest"
          path    = "code"
        }
      }
    }
  }

  depends_on = [
    google_project_service.main["run.googleapis.com"],
    google_binary_authorization_policy.main,
  ]
}

# 7b. Service-Scoped Cloud Run Deployer IAM (prevents rogue service creation across the project)
resource "google_cloud_run_v2_service_iam_member" "deployer_staging_admin" {
  project  = google_cloud_run_v2_service.staging.project
  location = google_cloud_run_v2_service.staging.location
  name     = google_cloud_run_v2_service.staging.name
  role     = "roles/run.admin"
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_cloud_run_v2_service_iam_member" "deployer_prod_admin" {
  project  = google_cloud_run_v2_service.prod.project
  location = google_cloud_run_v2_service.prod.location
  name     = google_cloud_run_v2_service.prod.name
  role     = "roles/run.admin"
  member   = "serviceAccount:${google_service_account.deployer.email}"
}
