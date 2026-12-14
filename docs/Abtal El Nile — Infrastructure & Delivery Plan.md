# Abtal El Nile — Infrastructure & Delivery Plan

Dec 9, 2026 · @Mohamed Orfy

One monorepo holds the app, plug-ins, contracts, Kubernetes manifests and infrastructure code. Every production change, code or config, is a Git commit that CI checks and Argo CD applies to the server's k3s cluster (a single VM, first on Azure for Students credit, ADR-013).

## Repository layout

```text
abtal-elnile/
├── app/
│   ├── src/abtal/
│   │   ├── platform/          # db, unit of work, outbox, inbox, auth, telemetry, settings
│   │   ├── sports/            # plug-in registry and contracts (the kernel)
│   │   ├── modules/
│   │   │   ├── athletes/      # api/ service/ domain/ repository/
│   │   │   ├── competitions/
│   │   │   ├── curation/
│   │   │   ├── rankings/
│   │   │   ├── search/
│   │   │   └── public_api/
│   │   ├── web/               # Jinja2 templates, HTMX routes, static files
│   │   ├── workers/           # outbox relay, event consumers
│   │   ├── adapter_runner/    # runs a source plug-in politely
│   │   ├── migrations/        # Alembic, inside the package so the image ships them
│   │   └── main.py            # one image, five run modes: api | worker | relay | adapter | migrate
│   ├── plugins/
│   │   ├── sport_squash/  sport_swimming/  sport_fencing/  sport_pentathlon/
│   │   └── source_wikipedia_squash/  (one more per source, each after its terms check)
│   ├── tests/                 # unit/ integration/ contract/ e2e/ chaos/
│   ├── Dockerfile
│   └── pyproject.toml         # uv, ruff, mypy, import-linter, pytest config
├── contracts/
│   ├── openapi.yaml
│   └── events/                # one JSON Schema per event type and version
├── deploy/
│   ├── bootstrap/             # Argo CD app-of-apps
│   ├── platform/              # CloudNativePG, RabbitMQ, Redis, Meilisearch, Keycloak,
│   │                          # OTel Collector, cloudflared, Sealed Secrets
│   └── app/
│       ├── base/              # Kustomize: api, worker, relay, adapter CronJobs, migrations job
│       └── overlays/prod/     # image tags (bumped by CI), replicas, resources
├── infra/
│   ├── ansible/               # inventory, roles: base, hardening, k3s, argocd-bootstrap
│   └── terraform/             # hosts/<provider> (the VM; azure first, ADR-013), Cloudflare
│                              # (DNS, tunnel, cache), backup bucket, Grafana Cloud
├── loadtests/                 # k6 scenarios and reports
├── docs/                      # PRD, ADRs, domain model, API, this plan (exported)
├── compose.yaml               # local dependencies
├── justfile                   # one-word commands: just dev, just test, just lint
└── .github/workflows/         # ci.yml, release.yml, terraform.yml
```

One repository keeps a change to code, contract and manifests in a single pull request. The plug-ins are separate Python packages inside it, each with its own `pyproject.toml` and entry point.

## Environments

Three environments; there is no staging cluster. The server (ADR-013: one VM, first on Azure for Students credit, sized for the 8 GB budget) has no room for a second copy, and v1 doesn't need one.

| Environment | Where | How it runs | Used for |
| --- | --- | --- | --- |
| Local | Your development machine | App on the host with `uv run` and hot reload; Postgres, RabbitMQ, Redis, Meilisearch and Keycloak from `compose.yaml` | Day-to-day coding, quick manual checks |
| CI | GitHub Actions runners | Testcontainers start real Postgres and RabbitMQ per test session; the full compose stack runs for end-to-end tests; manifests are rendered and validated with kubeconform | Every pull request and every merge |
| Production | One VM with k3s, first on Azure for Students (ADR-013) | Argo CD applies `deploy/` from `main` | The public site and the demo |

Without staging, safety comes from three things: contract and end-to-end tests in CI, backward-compatible database migrations (expand, then contract, never both in one release), and one-command rollback by reverting the tag commit.

## CI/CD pipeline

&#91;embedded content: CI/CD · 4 checks per pull request, 5 steps per release\]

Nothing in CI holds credentials for the server: Argo CD pulls from Git, so the cluster is never exposed to GitHub. Rollback is `git revert` of the tag commit. A failed smoke test marks the Argo CD app Degraded and alerts.

## Cluster layout

Requests reserve memory; limits cap it. The requests add up to about 4.7 GB with an adapter run and a migration in flight, leaving room for the OS, k3s and load-test spikes on an 8 GB server (ADR-013). Requests stay small and measured.

| Namespace | Workload | Kind | Replicas | Request (CPU, memory) | Limit (memory) |
| --- | --- | --- | --- | --- | --- |
| `abtal` | api | Deployment + HPA (2–4 at 70% CPU) | 2 | 100m, 192 Mi | 384 Mi |
| `abtal` | worker | Deployment | 1 | 100m, 192 Mi | 384 Mi |
| `abtal` | relay | Deployment (one active, via a Postgres advisory lock) | 1 | 50m, 96 Mi | 192 Mi |
| `abtal` | adapter-{source} | CronJob, `concurrencyPolicy: Forbid` | 0–1 | 200m, 256 Mi | 512 Mi |
| `abtal` | migrate | Job, Argo CD PreSync hook | 0–1 | 100m, 128 Mi | 256 Mi |
| `data` | postgres (CloudNativePG) | Cluster, 1 instance; databases `abtal` and `keycloak` | 1 | 500m, 1 Gi | 1.5 Gi |
| `data` | rabbitmq | StatefulSet | 1 | 200m, 384 Mi | 512 Mi |
| `data` | redis | Deployment | 1 | 50m, 128 Mi | 192 Mi |
| `data` | meilisearch | StatefulSet | 1 | 200m, 512 Mi | 768 Mi |
| `auth` | keycloak | Deployment | 1 | 250m, 768 Mi | 1 Gi |
| `edge` | cloudflared | Deployment | 2 | 20m, 64 Mi | 128 Mi |
| `observability` | otel-collector | Deployment | 1 | 100m, 192 Mi | 256 Mi |
| `argocd` | Argo CD | Helm chart, minimal | — | about 500 Mi in total | — |
| `kube-system` | sealed-secrets, CloudNativePG operator | Deployments | 1 each | 50m, 64 Mi each | 128 Mi |

Every app pod has liveness and readiness probes (`/health/live`, `/health/ready`), a PodDisruptionBudget for the api, and NetworkPolicies so only the api and workers can reach the data namespace.

## Secrets and configuration

| What | Where it lives | How it reaches the app |
| --- | --- | --- |
| Non-secret settings (log level, rate limits, feature flags) | ConfigMaps in `deploy/app/` | Environment variables, read by Pydantic settings |
| App secrets (database URL, RabbitMQ password, Meilisearch key, OIDC client secret) | **Sealed Secrets** committed in `deploy/`, encrypted with the cluster's public key | The controller decrypts them into Kubernetes Secrets |
| Cloudflare tunnel token | Sealed Secret | Mounted into `cloudflared` |
| R2 credentials for WAL backups | Sealed Secret | Referenced by the CloudNativePG cluster |
| Terraform state | R2 bucket (S3-compatible backend), versioned | Read by `terraform` in GitHub Actions |
| Cloudflare and Grafana API tokens | GitHub Actions encrypted secrets | Only the `terraform.yml` workflow can read them |
| GHCR push | GitHub's built-in `GITHUB_TOKEN` | CI only; the cluster pulls public images |

The Sealed Secrets private key is the one secret that cannot be rebuilt from Git. It is exported once after setup and stored offline (password manager plus an encrypted USB copy); the recovery runbook depends on it.

## Server setup

From an empty cloud account to a running site (ADR-013). Steps 2 to 8 are automated and don't depend on the provider except step 2's host module; rerunning them is safe. Moving to another host is the same procedure plus a Postgres restore (see Disaster recovery).

1. **Accounts (by hand, once).** The host's account (first: Azure for Students, activated through the GitHub Student Developer Pack, no credit card) with a service principal for Terraform and a budget alert on the credit; a domain added to Cloudflare's free plan (the pack offers a free one for a year); the backup bucket's account (R2, or Backblaze B2 without a card); Grafana Cloud. Their tokens go in a local `terraform.tfvars` that is never committed.
2. **`terraform apply`** (in `infra/terraform`): the active host module (`hosts/azure` first: network, a firewall allowing SSH from your address only, an 8 GB Ubuntu 24.04 VM with your SSH key); then DNS records, the tunnel, cache rules, the backup bucket (also holding Terraform's own state) and the Grafana Cloud stack. Outputs the server's address and the tunnel token, which you seal into `deploy/`.
3. **`ansible-playbook base.yml`**: packages, time sync, swap off (k3s prefers it), log rotation, node\_exporter.
4. **`ansible-playbook hardening.yml`**: SSH keys only and no root login, UFW allowing SSH from your address only (as the cloud firewall does), fail2ban, automatic security updates.
5. **`ansible-playbook k3s.yml`**: single-node k3s with Traefik, local-path storage on the boot volume, kubeconfig fetched to your machine.
6. **`ansible-playbook argocd-bootstrap.yml`**: installs Argo CD and the app-of-apps, then restores the Sealed Secrets key (or generates and exports a new one on first setup). From here Argo CD installs everything else from Git.
7. **Images.** CI publishes every image for `linux/arm64` and `linux/amd64`, so the host may be either.
8. **Check.** `kubectl get applications -n argocd` shows every app Synced and Healthy; the public URL answers through Cloudflare.

## Monitoring

SLOs come from the PRD; alerts fire on the symptoms a user would notice, plus the few internal signals that predict them. Alerts go from Grafana Cloud to email and a Telegram bot.

| Signal | Target or threshold | Measured by |
| --- | --- | --- |
| Availability (monthly) | 99% | Grafana Cloud synthetic check on the public URL every minute |
| Read latency | p95 < 150 ms at the API | OpenTelemetry server spans |
| Error rate | 5xx < 0.1% over 1 h | Server spans and Traefik metrics |
| Freshness | Publish to read models < 60 s (p95) | Span from event `occurred_at` to handler completion |
| Outbox lag | Alert if the oldest unsent row is older than 2 min | Relay metric |
| Dead-letter queues | Alert on any message | RabbitMQ metrics |
| Adapter runs | Alert after 2 failed runs in a row for one source | Kubernetes Job metrics |
| Backups | Alert if the last archived WAL is older than 15 min, or the weekly restore test fails | CloudNativePG metrics, restore job status |
| Server health | Alert above 85% disk or 90% memory | node\_exporter |
| Hosting credit | Alert at 50% and 80% of the Azure credit (ADR-013), so the move to the next host is planned | Azure budget alert by email |

## Testing strategy

| Level | What it covers | Tools | Runs |
| --- | --- | --- | --- |
| Unit | Domain rules, plug-in logic (`validate`, `performance`, `rank`), Arabic name normalizer, matching score | pytest, Hypothesis for property tests (for example, ranking is stable under input order) | Every push, < 30 s |
| Integration | Repositories, unit of work, outbox and inbox, relay, consumers, migrations up and down | pytest + Testcontainers (Postgres, RabbitMQ) | Every pull request |
| Contract | Plug-in contract suite, OpenAPI diff (oasdiff), Schemathesis, event schema validation | See the API & Contracts doc | Every pull request |
| End-to-end | CSV import → match → verify → publish → ranking, record and search updated → public page shows it | pytest + httpx against the compose stack | Every pull request |
| Load | Browse profiles, search, rankings; target 500 requests/s with p95 < 150 ms | k6, run on the VM against the in-cluster service, and from outside through Cloudflare | Week 4, then before each demo |
| Chaos | Kill the worker mid-import, kill the relay, stop RabbitMQ for 5 min, restart Postgres; assert no lost or duplicated results | Scripted kubectl actions + assertions | Week 4, recorded for the README |

Coverage targets: 90% for domain code and plug-ins, 80% overall. CI reports coverage from day one and blocks merges below those numbers from week 3.

## Disaster recovery

| Scenario | Data lost | Recovery |
| --- | --- | --- |
| A pod or worker crashes | None | Kubernetes restarts it; queued events and outbox rows are processed after restart |
| Bad deploy | None | `git revert` the tag commit; Argo CD rolls back within its sync interval. Migrations are expand-only, so old code still runs on the new schema |
| Postgres data corrupted or deleted by mistake | Up to the chosen recovery point | CloudNativePG point-in-time recovery from R2 into a new cluster, then switch the app's database secret |
| The VM or its disk is lost, the credit runs out, or we move host | ≤ 15 min of writes (none for a planned move) | Steps 2–8 of Server setup on the new VM, with that provider's host module (ADR-013), restoring the Sealed Secrets key; the Postgres cluster bootstraps from the offsite backup. Target: site back within 1 hour |
| The VM restarts (maintenance or a crash) | None | Cloudflare keeps serving cached pages; k3s and all workloads start automatically when it comes back |
| Meilisearch or Redis lost | None | Both are rebuilt: a reindex job replays from Postgres; Redis starts empty, which signs curators out of the console (their sessions live there) |

The full server-loss drill is rehearsed once on a second VM and timed for the README.

## Build order

The design documents are done ahead of plan, so implementation starts now. The first pull requests, in order:

1. **Repo skeleton:** uv workspace, `pyproject.toml` with ruff, mypy (strict), pytest and import-linter; pre-commit hooks; `justfile`; CI running lint and an empty test suite.
2. **Local stack:** `compose.yaml` with Postgres, RabbitMQ, Redis, Meilisearch and Keycloak; `just dev` starts everything.
3. **App skeleton:** settings, structured logging, OpenTelemetry, `/health` endpoints, the three entry points (api, worker, adapter), Dockerfile.
4. **Platform core:** async SQLAlchemy, unit of work, outbox and inbox tables, relay, a consumer base class; Alembic baseline migration; the `relay` and `migrate` run modes; integration tests with Testcontainers.
5. **Sports kernel:** plug-in protocols, registry with entry-point discovery and startup checks, the shared plug-in contract suite.
6. **First two plug-ins:** squash and swimming, with schemas and fixtures, to shape the contract before it is frozen.
7. **Athletes and competitions modules:** tables, repositories, services, migrations.
8. **Curation, first slice:** CSV import for one sport end to end through publish, with the outbox event — the first full run of the write path.
