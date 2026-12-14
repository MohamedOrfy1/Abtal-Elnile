#!/usr/bin/env bash
# Seal every production secret from deploy/secrets/prod.env with the cluster's public certificate,
# writing deploy/secrets/sealed/<namespace>.<name>.yaml and the kustomization that lists them.
# Only the cluster's Sealed Secrets controller can decrypt the result, so it is safe to commit.
#
#   kubeseal --fetch-cert --controller-namespace kube-system > deploy/secrets/cert.pem   # once
#   deploy/secrets/seal.sh                    # reads prod.env and cert.pem next to this script
#
# SEAL_CMD replaces kubeseal (tests use `cat` to see the plain secrets that would be sealed).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
env_file="${1:-$here/prod.env}"
cert="${CERT:-$here/cert.pem}"
out="$here/sealed"
seal="${SEAL_CMD:-kubeseal --cert $cert --format yaml}"

[[ -f "$env_file" ]] || { echo "no $env_file: copy prod.env.example and fill it in" >&2; exit 2; }
if [[ -z "${SEAL_CMD:-}" ]]; then
  [[ -f "$cert" ]] || { echo "no $cert: kubeseal --fetch-cert > $cert" >&2; exit 2; }
  command -v kubeseal >/dev/null || { echo "kubeseal is not installed" >&2; exit 2; }
fi

# The env file is a parameter, so ShellCheck can't follow it; prod.env.example lists its keys.
# shellcheck source=/dev/null
set -a; source "$env_file"; set +a
required=(ABTAL_DB_PASSWORD KEYCLOAK_DB_PASSWORD RABBITMQ_PASSWORD RABBITMQ_ERLANG_COOKIE
          MEILI_MASTER_KEY KEYCLOAK_ADMIN_PASSWORD ABTAL_WEB_CLIENT_SECRET GHCR_USERNAME GHCR_TOKEN
          CLOUDFLARE_TUNNEL_TOKEN GRAFANA_CLOUD_OTLP_ENDPOINT GRAFANA_CLOUD_INSTANCE_ID
          GRAFANA_CLOUD_TOKEN)
missing=()
for name in "${required[@]}"; do [[ -n "${!name:-}" ]] || missing+=("$name"); done
if (( ${#missing[@]} )); then echo "empty in $env_file: ${missing[*]}" >&2; exit 2; fi

mkdir -p "$out"
rm -f "$out"/*.yaml
files=()
sealed() {  # sealed <namespace> <name> <kubectl create secret arguments...>
  local namespace="$1" name="$2"; shift 2
  local file="$out/$namespace.$name.yaml"
  kubectl create secret "$@" --namespace "$namespace" --dry-run=client -o yaml "$name" \
    | $seal > "$file"
  files+=("sealed/$namespace.$name.yaml")
}

sealed data abtal-db generic --type kubernetes.io/basic-auth \
  --from-literal=username=abtal --from-literal=password="$ABTAL_DB_PASSWORD"
sealed data keycloak-db generic --type kubernetes.io/basic-auth \
  --from-literal=username=keycloak --from-literal=password="$KEYCLOAK_DB_PASSWORD"
sealed data rabbitmq generic \
  --from-literal=RABBITMQ_DEFAULT_USER=abtal --from-literal=RABBITMQ_DEFAULT_PASS="$RABBITMQ_PASSWORD" \
  --from-literal=RABBITMQ_ERLANG_COOKIE="$RABBITMQ_ERLANG_COOKIE"
sealed data meilisearch generic --from-literal=MEILI_MASTER_KEY="$MEILI_MASTER_KEY"
sealed auth keycloak generic \
  --from-literal=KC_DB_USERNAME=keycloak --from-literal=KC_DB_PASSWORD="$KEYCLOAK_DB_PASSWORD" \
  --from-literal=KC_BOOTSTRAP_ADMIN_USERNAME=admin \
  --from-literal=KC_BOOTSTRAP_ADMIN_PASSWORD="$KEYCLOAK_ADMIN_PASSWORD" \
  --from-literal=ABTAL_WEB_CLIENT_SECRET="$ABTAL_WEB_CLIENT_SECRET"
sealed abtal abtal-app generic \
  --from-literal=ABTAL_DATABASE_URL="postgresql+asyncpg://abtal:$ABTAL_DB_PASSWORD@postgres-rw.data.svc:5432/abtal" \
  --from-literal=ABTAL_RABBITMQ_URL="amqp://abtal:$RABBITMQ_PASSWORD@rabbitmq.data.svc:5672/abtal" \
  --from-literal=ABTAL_MEILI_API_KEY="$MEILI_MASTER_KEY" \
  --from-literal=ABTAL_OIDC_CLIENT_SECRET="$ABTAL_WEB_CLIENT_SECRET"
sealed abtal ghcr-pull docker-registry \
  --docker-server=ghcr.io --docker-username="$GHCR_USERNAME" --docker-password="$GHCR_TOKEN"
sealed edge cloudflared generic --from-literal=TUNNEL_TOKEN="$CLOUDFLARE_TUNNEL_TOKEN"
sealed observability grafana-cloud generic \
  --from-literal=GRAFANA_CLOUD_OTLP_ENDPOINT="$GRAFANA_CLOUD_OTLP_ENDPOINT" \
  --from-literal=GRAFANA_CLOUD_INSTANCE_ID="$GRAFANA_CLOUD_INSTANCE_ID" \
  --from-literal=GRAFANA_CLOUD_TOKEN="$GRAFANA_CLOUD_TOKEN"

{
  echo "# Written by seal.sh: the namespaces, then every sealed secret. Do not edit by hand."
  echo "apiVersion: kustomize.config.k8s.io/v1beta1"
  echo "kind: Kustomization"
  echo "resources:"
  echo "  - namespaces.yaml"
  for file in "${files[@]}"; do echo "  - $file"; done
} > "$here/kustomization.yaml"
echo "sealed ${#files[@]} secrets into $out"
