# GKE Autopilot: Google manages nodes, scaling, patching and hardening; we pay per pod
# request. Workload Identity and Dataplane V2 (NetworkPolicy enforcement) are built in.
resource "google_container_cluster" "this" {
  name     = var.name
  location = var.region

  enable_autopilot    = true
  network             = google_compute_network.this.id
  subnetwork          = google_compute_subnetwork.this.id
  deletion_protection = var.deletion_protection

  release_channel {
    channel = "REGULAR"
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
  }

  # CI and humans reach the control plane through the DNS endpoint, authorised by IAM.
  control_plane_endpoints_config {
    dns_endpoint_config {
      allow_external_traffic = true
    }
  }

  master_authorized_networks_config {
    dynamic "cidr_blocks" {
      for_each = var.master_authorized_cidrs
      content {
        cidr_block = cidr_blocks.value
      }
    }
  }

  secret_manager_config {
    enabled = false # secrets are synced by External Secrets (see deploy/k8s/overlays/gke)
  }

  depends_on = [google_project_service.this]
}
