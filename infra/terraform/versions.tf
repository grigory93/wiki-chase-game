terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 7.20.0"
    }
  }

  # Remote GCS backend (create the versioned state bucket first, or override via
  # `terraform init -backend-config="bucket=tf-state-<PROJECT_ID>"`).
  backend "gcs" {
    bucket = "tf-state-wiki-2-teams-game"
    prefix = "terraform/state/prod"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Cloud Billing Budgets API requires an explicit user quota project when invoked via ADC/WIF.
provider "google" {
  alias                 = "billing"
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}
