#!/usr/bin/env bash
# Deploy (or update) Triage on the GKE cluster created by deploy/terraform.
#
#   IMAGE_TAG=<sha> BOOTSTRAP=1 deploy/scripts/deploy.sh   # first deploy, by an admin
#   IMAGE_TAG=<sha> INSTALL_ESO=0 deploy/scripts/deploy.sh  # later deploys (what CI runs)
#
# Values come from the environment when set (CI: repository variables), otherwise from
# `terraform output` (needs the initialised state). Needs: gcloud, kubectl, envsubst, and
# helm + cluster-admin rights when INSTALL_ESO=1 (it creates CRDs and RBAC).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TF="terraform -chdir=$ROOT/deploy/terraform"
ESO_CHART_VERSION="2.14.0"
: "${IMAGE_TAG:?IMAGE_TAG (image tag pushed to Artifact Registry) is required}"

out() { $TF output -raw "$1"; }
export IMAGE_TAG
export PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
export REGISTRY="${REGISTRY:-$(out registry)}"
export CLUSTER_NAME="${CLUSTER_NAME:-$(out cluster_name)}"
export CLUSTER_LOCATION="${CLUSTER_LOCATION:-$(out cluster_location)}"
export DB_PRIVATE_IP="${DB_PRIVATE_IP:-$(out db_private_ip)}"
export APP_SERVICE_ACCOUNT="${APP_SERVICE_ACCOUNT:-$(out app_service_account)}"
export INGRESS_IP_NAME="${INGRESS_IP_NAME:-$(out ingress_ip_name)}"
# Without a domain of your own, sslip.io resolves <ip>.sslip.io to <ip>: enough for the
# Google-managed certificate.
export DOMAIN="${DOMAIN:-$(out ingress_ip).sslip.io}"

gcloud container clusters get-credentials "$CLUSTER_NAME" --location "$CLUSTER_LOCATION" --dns-endpoint

if [[ "${INSTALL_ESO:-1}" == "1" ]]; then
  echo "--> External Secrets Operator $ESO_CHART_VERSION"
  helm repo add external-secrets https://charts.external-secrets.io >/dev/null 2>&1 || true
  helm upgrade --install external-secrets external-secrets/external-secrets \
    --namespace external-secrets --create-namespace \
    --version "$ESO_CHART_VERSION" --wait
fi

# shellcheck disable=SC2016  # envsubst takes the variable *names*: no expansion wanted
render() {
  kubectl kustomize "$ROOT/deploy/k8s/overlays/gke" | envsubst \
    '$IMAGE_TAG $PROJECT_ID $REGISTRY $CLUSTER_NAME $CLUSTER_LOCATION $DB_PRIVATE_IP $APP_SERVICE_ACCOUNT $INGRESS_IP_NAME $DOMAIN'
}

echo "--> Namespace, config and secrets"
# Everything without a workload name label: namespace, SA, config, policies, services, HPAs.
render | kubectl apply -f - -l '!app.kubernetes.io/name'
kubectl -n triage wait externalsecret/triage-secrets --for=condition=Ready --timeout=120s

echo "--> Migrations (must succeed before the new pods roll out)"
kubectl -n triage delete job triage-migrate --ignore-not-found
render | kubectl apply -f - -l 'app.kubernetes.io/name=triage-migrate'
kubectl -n triage wait job/triage-migrate --for=condition=Complete --timeout=600s

echo "--> Workloads"
render | kubectl apply -f - -l 'app.kubernetes.io/name in (triage-api,triage-worker,triage-frontend)'
for d in triage-api triage-worker triage-frontend; do
  kubectl -n triage rollout status "deployment/$d" --timeout=600s
done

if [[ "${BOOTSTRAP:-0}" == "1" ]]; then
  echo "--> Demo bootstrap (back office if empty, KB index, simulated history)"
  kubectl -n triage delete job triage-bootstrap --ignore-not-found
  render | kubectl apply -f - -l 'app.kubernetes.io/name=triage-bootstrap'
  kubectl -n triage wait job/triage-bootstrap --for=condition=Complete --timeout=1800s
fi

echo "--> Smoke test (from inside the cluster: the API is not public)"
kubectl -n triage exec deploy/triage-api -- python -c \
  "import urllib.request as u; assert u.urlopen('http://localhost:8000/health/ready').status == 200"
kubectl -n triage exec deploy/triage-frontend -- node -e \
  "fetch('http://localhost:3000/api/health').then(r => process.exit(r.ok ? 0 : 1))"

echo "Deployed $IMAGE_TAG -> https://$DOMAIN (the certificate can take ~20 min the first time)"
