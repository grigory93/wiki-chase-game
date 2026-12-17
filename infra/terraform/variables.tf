variable "project_id" {
  description = "Target Google Cloud project ID."
  type        = string
  default     = "wiki-2-teams-game"
}

variable "scoping_project_id" {
  description = "Cloud Monitoring Metrics Scope project ID (defaults to project_id)."
  type        = string
  default     = "wiki-2-teams-game"
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Artifact Registry, and Cloud Build."
  type        = string
  default     = "us-central1"
}

variable "github_repository" {
  description = "GitHub repository in owner/repo format authorized via Workload Identity Federation."
  type        = string
  default     = "grigory93/wiki-chase-game"
}

variable "artifact_registry_repo" {
  description = "Artifact Registry Docker repository ID."
  type        = string
  default     = "wiki-chase"
}

variable "image_digest_uri" {
  description = "Immutable Artifact Registry container image URI with @sha256:<HEX> digest."
  type        = string
}

variable "wiki_user_agent" {
  description = "Wikimedia-compliant User-Agent header passed via WIKI_CHASE_WIKI_USER_AGENT."
  type        = string
  default     = "WikiChase/0.1 (https://github.com/grigory93/wiki-chase-game)"
}

variable "enable_binary_authorization_policy" {
  description = "Set true only after an initial verified Cloud Build run has created the built-by-cloud-build attestor."
  type        = bool
  default     = true
}

variable "binauthz_enforcement_mode" {
  description = "Binary Authorization enforcement mode (ENFORCED_BLOCK_AND_AUDIT_LOG or DRYRUN_AUDIT_LOG_ONLY)."
  type        = string
  default     = "ENFORCED_BLOCK_AND_AUDIT_LOG"
}

# --- Cloud Run Alerting Parameters (cloud-run-alert-configuration explicit defaults) ---

variable "cloud_run_services" {
  description = "Map of Cloud Run services to monitor and their max_instances ceilings."
  type = map(object({
    max_instances = number
  }))
  default = {
    "wiki-chase-game"         = { max_instances = 1 }
    "wiki-chase-game-staging" = { max_instances = 1 }
  }
}

variable "notification_channels" {
  description = "List of Cloud Monitoring notification channel resource names."
  type        = list(string)
  default     = []
}

variable "alert_notification_email" {
  description = "Optional email address to provision as a Cloud Monitoring notification channel and attach to all alerts and budgets."
  type        = string
  default     = ""
}

variable "billing_account_id" {
  description = "Optional Cloud Billing Account ID (e.g. 012345-6789AB-CDEF01) to provision a monthly FinOps budget alert guardrail."
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  description = "Monthly project FinOps budget threshold in whole USD when billing_account_id is set."
  type        = number
  default     = 25

  validation {
    condition     = var.monthly_budget_usd > 0 && floor(var.monthly_budget_usd) == var.monthly_budget_usd
    error_message = "monthly_budget_usd must be a positive integer (whole USD)."
  }
}

variable "availability_slo_target" {
  description = "Availability SLO target ratio (0.999 = 99.9%)."
  type        = number
  default     = 0.999
}

variable "latency_p95_threshold_ms" {
  description = "P95 request latency threshold in milliseconds."
  type        = number
  default     = 500
}

variable "latency_p99_threshold_ms" {
  description = "P99 request latency threshold in milliseconds."
  type        = number
  default     = 1000
}

variable "latency_window_slo_target" {
  description = "Fraction of 5m windows within 1h that must satisfy the latency threshold."
  type        = number
  default     = 0.99
}

variable "saturation_warning_ratio" {
  description = "Container instance saturation warning threshold relative to max_instances."
  type        = number
  default     = 0.80
}

variable "saturation_critical_ratio" {
  description = "Container instance saturation critical threshold relative to max_instances."
  type        = number
  default     = 0.95
}

variable "memory_saturation_ratio" {
  description = "P95 container memory utilization critical threshold (OOM Exit 137 prevention)."
  type        = number
  default     = 0.90
}

variable "cpu_saturation_ratio" {
  description = "P95 container CPU utilization warning threshold."
  type        = number
  default     = 0.85
}

variable "client_error_4xx_ratio" {
  description = "Maximum allowable ratio of 4xx client errors."
  type        = number
  default     = 0.10
}

variable "client_error_min_rate" {
  description = "Minimum request rate (req/s) guard for 4xx client error surge alerts."
  type        = number
  default     = 5.0
}

variable "traffic_drop_ratio" {
  description = "Throughput drop threshold ratio vs 1h moving average."
  type        = number
  default     = 0.20
}

variable "traffic_min_hourly_rate" {
  description = "Minimum hourly request rate (req/s) guard to prevent scale-to-zero false alarms."
  type        = number
  default     = 1.0
}

variable "traffic_surge_multiplier" {
  description = "Throughput spike multiplier vs 1h moving average baseline."
  type        = number
  default     = 3.0
}

variable "traffic_surge_min_rate" {
  description = "Minimum 5m request rate (req/s) guard for traffic surge anomaly."
  type        = number
  default     = 15.0
}

variable "billable_time_surge_multiplier" {
  description = "Billable compute time surge multiplier vs 1h moving average baseline."
  type        = number
  default     = 3.0
}

variable "billable_time_min_rate" {
  description = "Minimum 5m billable instance-seconds rate guard for FinOps anomaly."
  type        = number
  default     = 5.0
}

variable "retest_duration_buffer" {
  description = "PromQL retest duration for lookbacks <= 25h (omitted for lookbacks > 25h)."
  type        = string
  default     = "300s"
}
