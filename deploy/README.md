# Deployment (GCP)

```
deploy/
  docker/      backend.Dockerfile (API, worker and jobs share it), frontend.Dockerfile
  k8s/base/    Deployments, Services, HPAs, PDB, NetworkPolicies, migrate/bootstrap Jobs
  k8s/overlays/gke/   images, Workload Identity, Cloud SQL host, External Secrets, HTTPS Ingress
  terraform/   VPC + NAT, GKE Autopilot, Cloud SQL (Postgres 16 + pgvector), Artifact Registry,
               Secret Manager, IAM (Workload Identity, GitHub OIDC deployer)
  scripts/     deploy.sh (rollout), validate.sh (offline checks, also in CI)
```

## Architecture

```
            HTTPS (Google-managed cert)
 browser ─────────────────────────────▶ Global Application Load Balancer
                                                   │ (only public entry)
 ┌──────────────── GKE Autopilot, namespace triage ┼────────────────────────────┐
 │                                                 ▼                            │
 │  triage-frontend (Next.js BFF, 2-4 pods) ──API key──▶ triage-api (2-6 pods)  │
 │                                                         │  ClusterIP only,   │
 │  triage-worker (1-3 pods) ── claims tickets ──┐         │  NetworkPolicy     │
 │  Jobs: migrate (each deploy), bootstrap (once)│         │                    │
 │  External Secrets ◀── Secret Manager          ▼         ▼                    │
 └───────────────────────────────────── Cloud SQL Postgres 16 + pgvector ───────┘
                                          (private IP, TLS, PITR backups)
 egress via Cloud NAT ──▶ Gemini API
```

- **No key files.** Pods use Workload Identity (KSA `triage-app` ↔ GSA `triage-app`);
  GitHub Actions uses OIDC federation restricted to `main` of this repository.
- **Secrets** are in Secret Manager and synced to the `triage-secrets` Kubernetes Secret by
  External Secrets. Terraform generates the database password and API keys; the Gemini key
  is added by hand so it never lands in Terraform state.
- **Access:** the review UI sits behind Identity-Aware Proxy (`iap_members` in Terraform);
  the API is never exposed.
- **Hardening:** non-root, read-only root filesystem, all capabilities dropped, seccomp
  `RuntimeDefault`, Pod Security `restricted` on the namespace, default-deny ingress.
- **Rollout:** migrations run as a Job and must succeed before the Deployments are updated;
  `maxUnavailable: 0`; the worker gets 120 s to finish in-flight tickets on SIGTERM.

## First deployment

Prerequisites: a GCP project with billing, `gcloud`, `terraform`, `kubectl`, `helm`,
Docker. Expected cost of the demo setup: roughly €100-150/month (Autopilot pods, Cloud
SQL `db-g1-small`, load balancer, NAT) plus Gemini usage. `terraform destroy` removes it
(set `deletion_protection = false` first).

```bash
export PROJECT_ID=my-project REGION=europe-west1
gcloud auth login && gcloud auth application-default login
gcloud config set project $PROJECT_ID

# 1. Terraform state bucket (once)
gcloud storage buckets create gs://$PROJECT_ID-tfstate --location=$REGION \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://$PROJECT_ID-tfstate --versioning

# 2. Infrastructure (~15 min, mostly GKE and Cloud SQL)
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars   # set project_id
terraform init -backend-config="bucket=$PROJECT_ID-tfstate"
terraform apply

# 3. Gemini key (kept out of Terraform state)
printf %s "$GEMINI_API_KEY" | gcloud secrets versions add triage-gemini-api-key --data-file=-

# 4. Images
REGISTRY=$(terraform output -raw registry); TAG=$(git rev-parse --short HEAD)
gcloud auth configure-docker ${REGION}-docker.pkg.dev
cd ../.. && for c in backend frontend; do
  docker buildx build --platform linux/amd64 -f deploy/docker/$c.Dockerfile \
    -t $REGISTRY/$c:$TAG --push .
done

# 5. Deploy + demo data (synthetic back office, KB index, 30 days of simulated history)
IMAGE_TAG=$TAG BOOTSTRAP=1 deploy/scripts/deploy.sh
```

The script prints the URL (`https://<ip>.sslip.io` without a domain of your own; set
`DOMAIN=support.example.com` and point an A record to `terraform output ingress_ip`).
The managed certificate takes 15-30 minutes to become active the first time.

## Continuous delivery

`.github/workflows/deploy.yml` deploys every green commit on `main` (all workflows for the
commit must pass), pushes images tagged with the commit SHA (with SBOM and provenance) and
runs `deploy.sh` behind the GitHub `production` environment. To enable it, once:

```bash
cd deploy/terraform && terraform output -raw github_variables_command | sh   # needs gh CLI
```

Optionally add required reviewers to the `production` environment (Settings → Environments)
for a manual approval before each rollout. Until the variables exist the workflow skips.
The CI identity can push images and apply namespaced resources only: External Secrets
(CRDs, RBAC) is installed by the first, manual `deploy.sh`.

## Operations

| Task | Command |
|---|---|
| Logs | `kubectl -n triage logs deploy/triage-worker -f` (JSON, also in Cloud Logging) |
| Queue / health | `kubectl -n triage port-forward svc/triage-api 8000` then `/health/ready`, `/v1/metrics/summary` (API key) |
| Rollback | `kubectl -n triage rollout undo deploy/triage-api` (same for worker/frontend); migrations are additive |
| Rotate an API key | new version in Secret Manager → External Secrets refreshes within 1 h → `kubectl rollout restart` |
| Database restore | Cloud SQL point-in-time recovery (7 days) to a new instance |

## Local equivalents

| | |
|---|---|
| `make images` / `make app-up` | the same images with Docker Compose (Postgres in a container) |
| `make deploy-check` | `terraform validate` + every manifest rendered and schema-checked (kubeconform) |

## Not covered (deliberately)

- Multiple environments: the overlay pattern extends to `overlays/staging`; a single
  production-like environment keeps the portfolio's cost down.
- Queue-depth autoscaling of the worker (custom metric via Managed Prometheus): CPU-based
  for now, bounded at 3 pods to cap LLM spend.
- Cloud Armor / WAF rules in front of the load balancer (IAP already restricts who reaches
  the UI). Using the IAP identity header as the reviewer name is a small next step.
