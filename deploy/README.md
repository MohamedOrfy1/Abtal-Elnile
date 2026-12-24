# deploy/

What Argo CD applies to the production cluster (ADR-008, ADR-014). Everything here is plain
Kubernetes YAML rendered by Kustomize, plus pinned Helm charts for third-party operators; CI renders
and validates all of it (`just manifests`).

| Folder | Argo CD Application | Sync wave | What |
| --- | --- | --- | --- |
| `bootstrap/` | `root` (applied once by hand) | — | The app of apps: one Application per row below, and the Argo CD values |
| (Helm) | `sealed-secrets`, `cloudnative-pg` | -2 | The operators, from their official charts |
| `secrets/` | `secrets` | -1 | The namespaces, then every Sealed Secret |
| `platform/` | `platform` | 0 | Postgres (CloudNativePG), RabbitMQ, Redis, Meilisearch, Keycloak, cloudflared, Traefik settings, NetworkPolicies |
| (Helm) | `otel-collector` | 0 | OpenTelemetry Collector, sending to Grafana Cloud (ADR-011) |
| `app/overlays/prod` | `abtal` | 1 | The app: api (2–4 pods), worker, relay, the migrate Job (a Sync hook, before the pods), adapter CronJobs |

Versions match `compose.yaml`, so production runs what the tests ran against. The app image is
`ghcr.io/mohamedorfy1/abtal`, built for arm64 and amd64 by `release.yml`.

## Before the first deploy

1. **The domain** is `abtalelnile.dpdns.org`, with Keycloak at `auth.`. To change it, replace it in `platform/keycloak/config.env`,
   `platform/keycloak/keycloak.yaml` (Ingress host), and `app/overlays/prod/kustomization.yaml`
   (`ABTAL_PUBLIC_URL`, `ABTAL_OIDC_ISSUER`, the Ingress host). `ABTAL_ADAPTER_CONTACT` there is
   the adapters' public contact; without it they exit 3 without fetching.
2. **Argo CD can read this repository.** It is private: `argocd-bootstrap.yml` gives Argo CD a read-only deploy key
   from your machine (`infra/ansible/README.md`). Deploy keys work over SSH only, so the
   Applications use the `git@github.com:` address.
3. **Secrets.** Once the cluster runs Sealed Secrets:
   ```sh
   kubeseal --fetch-cert --controller-namespace kube-system --controller-name sealed-secrets-controller > deploy/secrets/cert.pem
   cp deploy/secrets/prod.env.example deploy/secrets/prod.env   # fill it in; it is git-ignored
   deploy/secrets/seal.sh                                       # writes deploy/secrets/sealed/*
   ```
   Without kubeseal installed, run it from its image:
   ```sh
   SEAL_CMD="docker run --rm -i -v $HOME/.abtal/cert.pem:/cert.pem:ro bitnami/sealed-secrets-kubeseal:0.41.2 --cert /cert.pem --format yaml" deploy/secrets/seal.sh
   ```
   Commit `cert.pem` and `sealed/`; keep `prod.env` and the controller's private key (exported
   once, infrastructure plan) in the password manager. The image is pulled with `ghcr-pull`, a
   read-only `read:packages` token, sealed like the rest.
4. **Admins and editors.** Keycloak starts with one administrator (`admin`, password from
   `prod.env`) and no users. Create curators and editors in the `abtal` realm; each must set up
   TOTP at first sign-in.

## Deploying and rolling back

`release.yml` publishes `sha-<commit>` for every green `main`. A deploy is a commit that changes
`newTag` in `app/overlays/prod/kustomization.yaml`; Argo CD runs `migrate` (a Sync hook in wave -1) then rolls
the pods. Rollback is `git revert` of that commit (migrations are expand-only, so the older
version still runs).

## Not here yet

- Postgres backups to the offsite bucket and the weekly restore test (ADR-009): the next change,
  with CloudNativePG's Barman Cloud plug-in.
- Moving adapter page snapshots from the `documents` volume to the bucket, and Cloudflare cache
  purges (step 16).
- Scoped Meilisearch keys: the app uses the master key until then.
