#!/usr/bin/env bash
# Offline checks for the deployment code (CI and `make deploy-check`): Terraform format and
# validity, then every rendered Kubernetes manifest against the API and CRD schemas.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
KUBECONFORM_IMAGE="ghcr.io/yannh/kubeconform:v0.7.0"
K8S_VERSION="1.33.0"

echo "--> terraform fmt / validate"
terraform -chdir="$ROOT/deploy/terraform" fmt -check -recursive
terraform -chdir="$ROOT/deploy/terraform" init -backend=false -input=false >/dev/null
terraform -chdir="$ROOT/deploy/terraform" validate

echo "--> kustomize render (base + gke overlay with sample values)"
kubectl kustomize "$ROOT/deploy/k8s/base" > "$OUT/base.yaml"
kubectl kustomize "$ROOT/deploy/k8s/overlays/gke" \
  | IMAGE_TAG=0123abc PROJECT_ID=my-project REGISTRY=europe-west1-docker.pkg.dev/my-project/triage \
    CLUSTER_NAME=triage CLUSTER_LOCATION=europe-west1 DB_PRIVATE_IP=10.0.0.3 \
    APP_SERVICE_ACCOUNT=triage-app@my-project.iam.gserviceaccount.com \
    INGRESS_IP_NAME=triage-ingress DOMAIN=203.0.113.10.sslip.io \
    envsubst > "$OUT/gke.yaml"
# shellcheck disable=SC2016  # a literal "${" left by envsubst
if grep -n '\${' "$OUT/gke.yaml"; then echo "unsubstituted placeholder" >&2; exit 1; fi

echo "--> kubeconform (Kubernetes $K8S_VERSION + CRD catalog)"
docker run --rm -v "$OUT:/m:ro" "$KUBECONFORM_IMAGE" -strict -summary \
  -kubernetes-version "$K8S_VERSION" -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /m/base.yaml /m/gke.yaml
