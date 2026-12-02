variable "project_id" {
  description = "GCP project that hosts the platform (billing enabled)."
  type        = string
}

variable "region" {
  description = "Region for the cluster, database and registry (Gemini is called over the internet)."
  type        = string
  default     = "europe-west1"
}

variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "triage"
}

variable "github_repository" {
  description = "owner/repo allowed to deploy through Workload Identity Federation (no key files)."
  type        = string
  default     = "GARRADHICHAM/Triage"
}

variable "db_tier" {
  description = "Cloud SQL machine tier. db-g1-small is enough for the demo; use db-custom-2-7680+ in production."
  type        = string
  default     = "db-g1-small"
}

variable "db_high_availability" {
  description = "Regional (HA) Cloud SQL instance. Doubles the database cost."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Protect the cluster and database from `terraform destroy`. Set false only for throwaway environments."
  type        = bool
  default     = true
}

variable "master_authorized_cidrs" {
  description = "CIDRs allowed to reach the GKE control plane (your IP, CI uses the DNS endpoint with IAM)."
  type        = list(string)
  default     = []
}

variable "iap_members" {
  description = "Who may open the review UI through Identity-Aware Proxy, e.g. [\"user:me@example.com\", \"group:support@example.com\"]."
  type        = list(string)
  default     = []
}
