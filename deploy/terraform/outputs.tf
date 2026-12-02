output "cluster_name" {
  value = google_container_cluster.this.name
}

output "cluster_location" {
  value = google_container_cluster.this.location
}

output "registry" {
  description = "Image prefix: <registry>/backend, <registry>/frontend."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.this.repository_id}"
}

output "db_private_ip" {
  description = "Goes into the GKE overlay ConfigMap (TRIAGE_DB_HOST)."
  value       = google_sql_database_instance.this.private_ip_address
}

output "ingress_ip_name" {
  description = "Global static IP reserved for the frontend Ingress."
  value       = google_compute_global_address.ingress.name
}

output "ingress_ip" {
  value = google_compute_global_address.ingress.address
}

output "app_service_account" {
  description = "Annotate the triage-app KSA with this (iam.gke.io/gcp-service-account)."
  value       = google_service_account.app.email
}

output "deployer_service_account" {
  value = google_service_account.deployer.email
}

output "workload_identity_provider" {
  description = "For google-github-actions/auth (repository variable GCP_WORKLOAD_IDENTITY_PROVIDER)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "github_variables_command" {
  description = "Run once to configure the Deploy workflow: `terraform output -raw github_variables_command | sh`."
  value = join("\n", [for k, v in {
    GCP_PROJECT_ID                 = var.project_id
    GCP_REGION                     = var.region
    GCP_WORKLOAD_IDENTITY_PROVIDER = google_iam_workload_identity_pool_provider.github.name
    GCP_DEPLOYER_SERVICE_ACCOUNT   = google_service_account.deployer.email
    TRIAGE_REGISTRY                = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.this.repository_id}"
    GKE_CLUSTER                    = google_container_cluster.this.name
    GKE_LOCATION                   = google_container_cluster.this.location
    TRIAGE_DB_PRIVATE_IP           = google_sql_database_instance.this.private_ip_address
    TRIAGE_APP_SERVICE_ACCOUNT     = google_service_account.app.email
    TRIAGE_INGRESS_IP_NAME         = google_compute_global_address.ingress.name
    TRIAGE_DOMAIN                  = "${google_compute_global_address.ingress.address}.sslip.io"
  } : "gh variable set ${k} --repo ${var.github_repository} --body '${v}'"])
}
