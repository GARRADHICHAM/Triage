# Application secrets in Secret Manager, synced into the cluster by External Secrets.
# Generated ones are created here; the Gemini key is added by hand (never in Terraform state):
#   printf %s "$KEY" | gcloud secrets versions add triage-gemini-api-key --data-file=-
resource "random_password" "frontend_api_key" {
  length  = 48
  special = false
}

locals {
  generated_secrets = {
    db-password      = random_password.db.result
    frontend-api-key = random_password.frontend_api_key.result
    # Backend API keys (JSON name -> key); the frontend BFF is the only client.
    api-keys = jsonencode({ frontend = random_password.frontend_api_key.result })
  }
}

resource "google_secret_manager_secret" "generated" {
  for_each  = local.generated_secrets
  secret_id = "${var.name}-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.this]
}

resource "google_secret_manager_secret_version" "generated" {
  for_each    = local.generated_secrets
  secret      = google_secret_manager_secret.generated[each.key].id
  secret_data = each.value
}

resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "${var.name}-gemini-api-key"
  replication {
    auto {}
  }
  depends_on = [google_project_service.this]
}
