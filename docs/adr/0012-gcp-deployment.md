# ADR 0012 — Deployment on GCP: GKE Autopilot, Cloud SQL, Terraform, Kustomize

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The platform has four runtime parts (Next.js BFF, FastAPI API, queue worker, one-off jobs)
and one stateful dependency (Postgres with pgvector, also the queue and the LangGraph
checkpointer). Requirements: reproducible infrastructure, no long-lived credentials, the
API never public, safe migrations, a cost that suits a portfolio project.

## Decision

| Concern | Choice | Why / alternative rejected |
|---|---|---|
| Compute | **GKE Autopilot** (regional) | Kubernetes as required, without managing nodes; pay per pod request. Cloud Run was simpler but the brief asks for Kubernetes, and the worker is a long-running consumer. |
| Database | **Cloud SQL Postgres 16**, private IP, TLS only, PITR | Managed backups/patching; pgvector is supported. AlloyDB is faster for vectors but 5-10x the cost at this size. |
| Images | One backend image for API, worker and jobs; Next.js standalone image | One artefact to scan and promote; the baseline classifier is trained *in the build* from the checksum-pinned dataset, so the image is self-contained and reproducible. |
| Manifests | **Kustomize** base + `gke` overlay | Plain YAML, reviewable diffs; Helm templating would add indirection for a single app. |
| Secrets | **Secret Manager + External Secrets Operator** | Secrets stay in GCP; rotation without redeploying manifests. The Gemini key is added by hand so it never enters Terraform state. |
| Identity | **Workload Identity** (pods), **GitHub OIDC federation** (CI) | No service-account key files anywhere. |
| Exposure | Global HTTPS LB → frontend only, **Identity-Aware Proxy**; API is ClusterIP behind a NetworkPolicy | The review UI has no login of its own; IAP gives Google-account access control without writing auth code. |
| Migrations | Job before the Deployments roll out | A failed migration stops the deploy before any pod runs new code; migrations are additive so a rollback of pods is safe. |

## Verified locally (no GCP project needed)

- Both images build; the full app runs from them with Docker Compose (`make app-up`): a
  ticket goes API → queue → worker → `awaiting_review` and the UI renders.
- Both images run with the cluster's constraints: read-only root filesystem, non-root,
  all capabilities dropped.
- `terraform validate`, and all 40 rendered Kubernetes resources validated against the
  Kubernetes 1.33 and CRD schemas (kubeconform) — in CI too (`ci-deploy.yml`).

Not verified until a real `terraform apply`: IAM propagation, IAP on the Ingress, the
managed certificate. The deployment guide lists the expected first-run delays.

## Incident found while building

The seed command used `TRUNCATE ... CASCADE`, which also emptied `tickets` (it references
`customers`). Harmless in development, destructive in a bootstrap job. It now deletes the
back-office tables only, has `--if-empty` for jobs, and a regression test.

Also: Docker Desktop silently produced zero-filled files in images when the host disk ran
out of space during a build (its VM disk is a sparse file). The CI smoke test runs the
interpreter inside the built image, which catches this class of corrupted artefact.

## Consequences

- Cost: about €100-150/month for the demo (Autopilot pods, Cloud SQL `db-g1-small`, LB,
  NAT) plus Gemini usage; `deletion_protection` must be lifted to destroy.
- Single environment; a `staging` overlay and a second Terraform workspace are the
  extension path.
- Worker autoscaling is CPU-based and capped at 3 pods (bounds LLM spend); a queue-depth
  metric would be more accurate.
