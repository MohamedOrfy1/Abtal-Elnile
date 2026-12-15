# Abtal El Nile — Architecture & ADRs

Dec 9, 2026 · @Mohamed Orfy

Abtal El Nile is a modular monolith with a microkernel core: a small, stable core owns athletes, competitions, curation and events, and each sport and each data source is a plug-in. It ships as one FastAPI app plus workers on k3s.

## Architecture at a glance

&#91;embedded content: architecture at a glance · core, 2 plug-in types, 3 run modes, 5 stores\]

Plug-ins register with the core at startup; source plug-ins map what they fetch onto a sport plug-in's schema. The same image runs in five modes, one per workload: `api`, `worker` (event consumers), `relay` (outbox to RabbitMQ), `adapter` (one source run) and `migrate` (Alembic, before each deploy). There is one codebase and one build.

## Write path

&#91;embedded content: write path · one result from ingest to read models\]

Public pages and the API read only the read models, so they stay fast and keep working if workers or RabbitMQ are down. Any read model can be rebuilt from Postgres.

## ADR index

Fourteen ADRs. The production host has moved three times, each time by a new ADR, and everything else in ADR-008 stands: the home laptop became unavailable (ADR-012, Oracle Cloud), then Oracle's sign-up needed a credit card the developer doesn't have, so ADR-013 made the setup host-portable, starting on Azure for Students credit. Before anything ran there, a VPS that can be paid for from Egypt replaced Azure as the first host (ADR-014).

| ADR | Decision | Status |
| --- | --- | --- |
| ADR-001 | Modular monolith with a microkernel core: sports and sources are plug-ins | Accepted |
| ADR-002 | Results stored as JSONB, validated by a versioned JSON Schema from the sport plug-in | Accepted |
| ADR-003 | Python 3.13 and FastAPI, strictly typed, in a layered structure | Accepted |
| ADR-004 | Server-rendered HTMX frontend with Jinja2 templates | Accepted |
| ADR-005 | Transactional outbox, relayed to RabbitMQ, consumed by idempotent workers | Accepted |
| ADR-006 | Meilisearch for bilingual athlete search, with our own Arabic name normalization | Accepted |
| ADR-007 | Source adapters run as Kubernetes CronJobs and feed the review queue | Accepted |
| ADR-008 | Single-node k3s on a home laptop behind Cloudflare Tunnel, set up by Ansible and Terraform, deployed by Argo CD | Accepted; host superseded by ADR-012 |
| ADR-009 | Postgres run by CloudNativePG, with WAL backups to Cloudflare R2 | Accepted |
| ADR-010 | Curator sign-in through Keycloak (OIDC, roles, MFA) | Accepted |
| ADR-011 | OpenTelemetry for traces, metrics and logs, sent to Grafana Cloud's free tier | Accepted |
| ADR-012 | Production on an Oracle Cloud Always Free Arm VM (4 OCPUs, 24 GB) in place of the laptop; images built for arm64 and amd64 | Superseded by ADR-013 (host); multi-arch images stand |
| ADR-013 | A host-portable single VM, starting on Azure for Students credit; moving host is the disaster-recovery procedure | Accepted; first host superseded by ADR-014 |
| ADR-014 | The first host is a monthly VPS from EngHosting, rented by hand and set up by the same Ansible | Accepted |

## Application ADRs

### ADR-001: Modular monolith with a microkernel core

**Context.** The parts most likely to change are sports (rules, formats, scoring) and data sources (sites, page layouts). Everything else (athletes, competitions, curation, publishing) is the same for every sport. One developer has four weeks.

**Decision.** One deployable application with a small core and two plug-in types:

- **Core:** athlete identity and merging, organizations, competitions and events, the curation workflow (staging → verified → published), audit log, outbox and events, read-model projections, plug-in registry.
- **Sport plug-ins:** versioned result schemas, validation, performance value, ranking rule, record rule, display template, CSV mapping.
- **Source plug-ins:** fetch, parse, map to a sport schema, source IDs, rate limits, schedule.

Plug-ins live in-repo under `plugins/`, are discovered through Python entry points and are validated at startup. They are pure: no database access, and no network access except a source plug-in's `fetch`. The core does all I/O. Import rules, checked in CI by import-linter, stop plug-ins from importing core internals and stop core modules from importing each other's internals.

**Alternatives considered.**

- *Microservices:* real network boundaries, but a month of plumbing (service discovery, distributed transactions, many pipelines) for no user-facing gain at this scale.
- *Plain modular monolith:* simpler, but adding a sport would mean edits across several modules.

**Consequences.**

- Adding a sport or a source means adding a plug-in package with zero core changes. The demo will show this.
- The plug-in API needs care. Squash and swimming are built first and the contract is extracted from them; weightlifting and pentathlon then prove it holds.
- No hot-loading, sandboxing or third-party plug-ins: four sports don't need them.

### ADR-002: Results as JSONB validated by versioned JSON Schemas

**Context.** Each sport records results differently: game scores, times, lift attempts, per-discipline points. Pentathlon changed its format in 2025, so a sport's shape can change over time.

**Decision.** Shared columns (athlete, event, rank, status, source, published\_at) are relational. The sport-specific part is a `payload` JSONB column plus `schema_version`. The sport plug-in owns the JSON Schemas and validates on write. Each result also stores a `performance` value computed by the plug-in, used for sorting and ranking.

**Alternatives considered.** A table per sport (strong typing, but every new sport needs a migration and core queries multiply); entity-attribute-value (flexible but slow and hard to validate).

**Consequences.** New sports need no migration. Old results keep their schema version forever, so a format change never rewrites history. Queries into the payload need GIN or expression indexes, added only where a query needs them.

### ADR-003: Python 3.13 and FastAPI

**Context.** The developer prefers Python. The workload is read-heavy and I/O-bound, with no heavy computation.

**Decision.** FastAPI with Pydantic v2 and async SQLAlchemy 2.0, with Alembic for migrations. Layers inside each module: `api` → `service` → `domain` ← `repository`. Quality gates in CI: ruff, mypy in strict mode, pytest with Testcontainers for real Postgres and RabbitMQ, and contract tests against the OpenAPI spec.

**Alternatives considered.** Go and Java/Spring send a stronger "backend" signal to some reviewers, but learning a new stack would eat the month.

**Consequences.** Fast to build. The quality signal comes from typing, tests and structure rather than the language.

### ADR-004: Server-rendered HTMX frontend

**Context.** The frontend is not the focus. Public pages must be fast, cacheable at the edge, and work in Arabic (right-to-left) and English.

**Decision.** Jinja2 templates rendered by FastAPI, with HTMX for partial updates (search-as-you-type, filters, curator review tables). There is no separate frontend app or build pipeline.

**Alternatives considered.** Next.js: richer UI, but a second app, language and deployment.

**Consequences.** One codebase. Public pages are plain HTML that Cloudflare can cache. Rich client-side interactions are limited, which v1 doesn't need.

## Data flow ADRs

### ADR-005: Transactional outbox, RabbitMQ and idempotent workers

**Context.** Publishing a result must update rankings, records, search and caches within 60 seconds (PRD freshness target). Writing to the database and publishing a message are two systems; if one succeeds and the other fails, read models silently drift.

**Decision.**

1. A state change and its event are written in the same Postgres transaction: the event goes into an `outbox` table.
2. A relay process reads unsent outbox rows (`FOR UPDATE SKIP LOCKED`), publishes them to RabbitMQ with publisher confirms, then marks them sent.
3. Workers consume with FastStream. Each handler is idempotent: it records processed event IDs in an `inbox` table and skips duplicates.
4. Failed messages retry with backoff, then go to a dead-letter queue with an alert.

Events are versioned JSON with a schema in the repo (`result.published.v1`, `result.retracted.v1`, `athlete.merged.v1`).

**Alternatives considered.** Kafka or Redpanda (replayable log, but heavy for one small VPS and more than this volume needs); Redis Streams (light, but weaker routing and dead-lettering); writing to the database and then publishing directly (the dual-write problem this ADR exists to avoid).

**Consequences.** At-least-once delivery with effectively-once processing. Read models are eventually consistent. Any read model can be rebuilt by replaying from the database. One more component (RabbitMQ) to run and monitor.

### ADR-006: Meilisearch for bilingual search

**Context.** Fans type names in Arabic or English, with spelling variants (Mohamed, Mohammed, محمد) and typos. The cluster has limited memory.

**Decision.** Meilisearch holds a search projection of athletes, clubs and competitions, updated by a worker on events. Before indexing and querying, our own normalizer folds Arabic letter variants (أ إ آ → ا, ة → ه, ى → ي, tashkeel removed) and adds known transliteration variants as synonyms.

**Alternatives considered.** OpenSearch (powerful, but around 2 GB of RAM); Postgres with `pg_trgm` (no extra component, but weaker relevance and typo tolerance).

**Consequences.** Good typo-tolerant search on a small footprint. Search is a rebuildable projection, never a source of truth. The normalizer is ours to test, which makes a good unit-test showcase.

### ADR-007: Source adapters as plug-ins run by Kubernetes CronJobs

**Context.** Results come from public sites (SquashInfo, World Aquatics, IWF, UIPM). Scraped data can be wrong, and sites can change layout or limit access.

**Decision.** Each source is a source plug-in (ADR-001). A Kubernetes CronJob per source runs the shared adapter runner with that plug-in. The runner fetches politely (robots.txt, per-host rate limit, retries with backoff), saves each raw page to object storage as provenance, parses into staged results keyed on the source's own IDs, and hands them to the curation core. Nothing from an adapter is published without review.

**Alternatives considered.** Celery beat or APScheduler inside the app (fewer moving parts, but scheduling becomes invisible and a crash affects the API).

**Consequences.** Scheduling, history and retries are visible in Kubernetes. Re-runs never duplicate results. A layout change breaks one plug-in's parser tests, not the platform. Each source's terms of use must be checked before its adapter ships.

## Platform ADRs

### ADR-008: Single-node k3s on a home server

> **Status.** Accepted. Its choice of host, the laptop, is superseded by ADR-012; the rest (single-node k3s, Traefik, Cloudflare Tunnel, Ansible and Terraform, Argo CD, images from CI) stands. Kept as written for the record.

**Context.** The server is the developer's old laptop: Ryzen 5 3500U (4 cores, 8 threads), 8 GB RAM, 512 GB SSD, on a home internet connection. Home connections usually have no static public IP, may sit behind carrier-grade NAT, and are hit by power and internet cuts.

**Decision.**

- Ubuntu Server 24.04 LTS, headless, with lid-close sleep disabled. An Ansible playbook hardens the OS (SSH keys only, firewall, automatic security updates) and installs k3s.
- Single-node k3s, with Traefik as ingress.
- Public traffic arrives through **Cloudflare Tunnel**: `cloudflared` runs in the cluster and keeps an outbound connection to Cloudflare. No router ports are opened, the home IP stays hidden, and it works behind carrier-grade NAT. TLS ends at Cloudflare, so cert-manager is not needed.
- Terraform manages the cloud side: Cloudflare DNS, the tunnel, cache rules, R2 buckets and the Grafana Cloud stack.
- Argo CD syncs the cluster from `deploy/` in Git. GitHub Actions builds, tests and scans images (Trivy) and pushes them to GitHub Container Registry; the laptop never builds.
- Cloudflare caches public pages, so cached pages keep serving for a while when the laptop or the home internet is down.

Memory budget (estimates, to be measured in week 4):

| Component | RAM (GB) |
| --- | --- |
| OS and k3s system pods | 1.2 |
| Postgres (CloudNativePG) | 1.0 |
| Keycloak | 0.8 |
| App: 2 API pods, 1 worker, 1 adapter job | 0.8 |
| Argo CD | 0.5 |
| Meilisearch | 0.4 |
| RabbitMQ | 0.3 |
| OpenTelemetry Collector | 0.15 |
| Redis | 0.1 |
| CloudNativePG operator | 0.1 |
| cloudflared | 0.05 |
| **Total** | **≈ 5.4 of 8** |

**Alternatives considered.** A rented VPS (static IP and better uptime, but a monthly bill); port forwarding with dynamic DNS (exposes the home IP and fails behind carrier-grade NAT); Docker Compose (simpler, but no orchestration story).

**Consequences.**

- Infrastructure costs almost nothing: a domain name, plus the free tiers of Cloudflare, R2 and Grafana Cloud.
- One machine and one disk: availability is limited by home power and internet. Offsite WAL backups to R2 (ADR-009) are essential.
- Load tests report two numbers: the app measured on the local network, and through Cloudflare.
- Moving to a cloud VPS later means rerunning the Ansible playbook on the new machine and pointing the tunnel at it.

### ADR-009: Postgres run by CloudNativePG

**Context.** The PRD sets RPO ≤ 15 minutes and RTO ≤ 1 hour, with a tested restore.

**Decision.** The CloudNativePG operator runs Postgres 17 in the cluster, with continuous WAL archiving and daily base backups to Cloudflare R2. A scheduled job restores the latest backup into a scratch cluster each week and runs a smoke query.

**Alternatives considered.** A plain StatefulSet with `pg_dump` (simpler, but no point-in-time recovery); managed Postgres (over budget).

**Consequences.** Point-in-time recovery and a recorded restore test, both strong signals. The operator is one more thing to learn.

### ADR-010: Curator sign-in through Keycloak

**Context.** Only curators and editors sign in. The PRD asks for OIDC, roles and MFA for editors.

**Decision.** Keycloak as the identity provider: OIDC authorization code flow with PKCE, realm roles `curator` and `editor`, and TOTP required for editors. The app validates tokens and maps roles to permissions.

**Fit.** Keycloak needs about 0.8 GB, which fits in the server's memory budget (ADR-008, and with room to spare on ADR-012's 24 GB). The fallback, built-in auth with argon2 and TOTP behind the same permission layer, stays documented in case memory runs short.

**Consequences.** Standards-based auth that a reviewer will recognize. The app never stores curator passwords in the Keycloak setup.

### ADR-011: OpenTelemetry to Grafana Cloud

**Context.** The demo must show one published result traced from the API through RabbitMQ to rankings and search, plus dashboards for the PRD targets. Self-hosting Prometheus, Loki and Tempo would use more memory than the app itself.

**Decision.** The app and workers are instrumented with OpenTelemetry (FastAPI, SQLAlchemy, aio-pika and httpx instrumentations), with trace context carried inside RabbitMQ message headers. An OpenTelemetry Collector in the cluster sends traces, metrics and logs to Grafana Cloud's free tier. SLO dashboards and alerts cover read latency, freshness, error rate and dead-letter queue depth.

**Alternatives considered.** The self-hosted Grafana stack (full control, but too heavy for this cluster).

**Consequences.** End-to-end traces across the queue, at no cost. Because it's OpenTelemetry, moving to a self-hosted backend later only changes the Collector's config.

### ADR-012: Production on an Oracle Cloud Always Free Arm VM

**Status.** Accepted, December 2026. Supersedes ADR-008's choice of host. Its own choice of host is superseded by ADR-013 (Oracle's sign-up needs a credit card); its multi-arch images and the rest stand. Kept as written for the record.

**Context.** The home laptop ADR-008 was sized for is no longer available. The project still needs a public deployment at little or no cost, and keeping the rest of ADR-008 (single-node k3s, Cloudflare Tunnel, Ansible and Terraform, Argo CD) keeps the platform story the project is built to show. Options weighed: Oracle Cloud Always Free, a small paid VPS, managed platforms, managed Kubernetes on sign-up credits, and no public deployment.

**Decision.**

- Production runs on one **Oracle Cloud Infrastructure (OCI) Always Free** VM: shape `VM.Standard.A1.Flex` (Ampere, arm64) with 4 OCPUs and 24 GB RAM (the whole Always Free Arm allowance) and a boot volume within the free block storage, Ubuntu Server 24.04 LTS for aarch64, in the account's home region (chosen at sign-up; it can't be changed later, so pick one near Egypt with Arm capacity).
- **Unchanged from ADR-008:** single-node k3s with Traefik; public traffic only through Cloudflare Tunnel (no HTTP ports open, TLS at Cloudflare); Argo CD syncs `deploy/` from Git; CI builds, scans (Trivy) and pushes images to GitHub Container Registry, and the server never builds; Ansible sets up the OS and k3s; CloudNativePG backs up to R2 (ADR-009).
- **Network:** a VCN with one public subnet. Its security list allows only SSH, and only from the administrator's address (a Terraform variable); UFW on the host repeats the rule. Nothing else is open, since the tunnel connects outward.
- **Terraform gains the OCI provider** and now creates the server too: VCN, subnet, security list, instance and SSH key, beside the Cloudflare, R2 and Grafana Cloud resources it already managed. Its state is kept in an R2 bucket (S3 backend), not on a laptop.
- **Images are multi-arch** (`linux/arm64` and `linux/amd64`) from one Dockerfile with `docker buildx`, so the same tag runs on the server and on x86 or Apple development machines. CI's image check runs on arm64 too.
- **Memory:** the ADR-008 budget (about 5.4 GB) now sits in 24 GB. Requests and limits stay small and honest, measured rather than padded, which keeps the load and chaos numbers meaningful; the headroom absorbs spikes, a second API replica under load, and a staging namespace if one is ever wanted.

**Alternatives considered.**

- A small paid VPS (Hetzner, about €4–8 a month): reliable and no capacity lottery, but a bill. It is the fallback, and the same Terraform and Ansible shape moves there by swapping the provider module.
- Managed platforms (Fly.io or Render, Neon, CloudAMQP, Meilisearch Cloud): least to operate, but they drop the Kubernetes, Argo CD and Terraform story and would replace ADR-007's CronJobs and ADR-009's operator.
- Managed Kubernetes on sign-up credits: real managed Kubernetes, but the credits expire within months.
- No public deployment (k3d plus a recorded demo): free, but no live URL.

**Consequences.**

- Infrastructure still costs almost nothing: a domain name and free tiers. Oracle asks for a payment card at sign-up for verification.
- Three times the memory of the laptop, and data-centre power and networking instead of a home connection: the 99% availability target becomes easier to meet, and the home-network failure modes (power cuts, carrier-grade NAT, lid and battery care) go away.
- **Capacity:** free Arm capacity is often exhausted in busy regions, so creating the VM may need retries. Terraform makes retrying cheap.
- **Reclamation:** Oracle may reclaim Always Free instances it judges idle (its published rule, at the time of writing, looks at CPU, network and, for Arm shapes, memory use staying low for a week). A running platform using about 5 GB of 24 is above that line, and monitoring watches it. Converting the account to Pay As You Go removes idle reclamation while Always Free resources stay free; that is the owner's choice, with a budget alert if taken.
- **Arm:** every image must exist for arm64. Our own is built for both; the third-party images (Postgres via CloudNativePG, RabbitMQ, Redis, Meilisearch, Keycloak, cloudflared, Argo CD, the OpenTelemetry Collector) publish arm64 builds, which the first deployment confirms.
- **One vendor, one VM, one disk:** a lost VM is recovered as ADR-008 planned for the laptop: rebuild with Terraform and Ansible, restore Postgres from R2. If Oracle becomes unusable, the same steps target the VPS fallback.
- Load tests report two numbers, as before: through Cloudflare from outside (a CI runner or another machine), and the app's own, from k6 run on the VM against the in-cluster service. The "home network" number is gone.

### ADR-013: A host-portable single VM, starting on Azure for Students

**Status.** Accepted, December 2026. Its first host (Azure) is superseded by ADR-014; host portability, offsite backups and the move procedure stand. Supersedes ADR-012's choice of host; ADR-012's multi-arch images and ADR-008's platform (single-node k3s, Traefik, Cloudflare Tunnel, Ansible and Terraform, Argo CD, images from CI) stand.

**Context.** Oracle Cloud's sign-up asks for a credit card for verification, and the developer has only an Egyptian debit card. The GitHub Student Developer Pack offers Azure for Students: free services and $100 of credit, with no credit card required. That credit pays for a VM big enough for the stack for about two months, not a year. So the first host is temporary by design, and the real decision is to make changing host cheap.

**Decision.**

- **Host now:** one Linux VM on an Azure for Students subscription, sized for the ADR-008 memory budget (about 5.4 GB in use, so an 8 GB size), Ubuntu Server 24.04 LTS, x86 or Arm, whichever size the credit and the subscription's allowed regions favour (the image is built for both, ADR-012). The size and region are Terraform variables, checked against Azure's pricing when applying.
- **Host-portable infrastructure.** Terraform keeps the host behind one small module per provider (`infra/terraform/hosts/<provider>`: network, firewall allowing SSH from the administrator only, VM, SSH key) with the same outputs: address and admin user. Azure comes first; Oracle and Hetzner modules can be added when needed. The rest of the Terraform (Cloudflare DNS, the tunnel, cache rules, the backup bucket, Grafana Cloud) doesn't depend on the host. Ansible and everything in `deploy/` run unchanged on any Ubuntu VM.
- **Moving host is the disaster-recovery procedure**, rehearsed rather than improvised: build the new VM (Terraform, Ansible), bootstrap Argo CD with the Sealed Secrets key, restore Postgres from the offsite backup (ADR-009), let Meilisearch reindex, and the tunnel follows the cluster, so DNS doesn't change. The site serves cached pages during the move.
- **Credit watch.** An Azure budget alert at 50% and 80% of the credit, and a calendar check a few weeks before it runs out, so the move happens on our schedule, not when the subscription is disabled.
- **Backups off the host's cloud.** Postgres backups never live only in the subscription: they go to an S3-compatible bucket at another provider (R2, or Backblaze B2 if R2 needs a card the developer can't add), so a disabled subscription loses nothing.

**Alternatives considered.**

- Oracle Cloud Always Free (ADR-012): the best free fit, but blocked by the card check; still worth retrying if the debit card is accepted with international payments enabled.
- A paid VPS through PayPal (Hetzner, Netcup, Contabo): a few euros a month, payable with the debit card via PayPal; the natural next host when the credit ends.
- Heroku's student credit: too small for RabbitMQ, Meilisearch, Keycloak and CloudNativePG, and drops the Kubernetes design.
- A spare home computer: free and fits ADR-008's original design, if one becomes available.

**Consequences.**

- Production can start now, without a credit card.
- The first host lasts about two months; the next is expected to be a paid VPS through PayPal or Oracle if the card works. Each move is a rehearsal of the recovery runbook, which the project wanted to show anyway.
- Two Terraform host modules may exist over time; only the active one is applied.
- When an Azure for Students credit runs out, the subscription is disabled rather than billed: the cost risk is losing the VM, which the offsite backups cover.

### ADR-014: The first host is a monthly VPS from EngHosting

**Status.** Accepted, December 2026. Supersedes ADR-013's choice of first host. The rest of ADR-013 stands: a host-portable VM, backups at another provider, and moving host as the disaster-recovery procedure.

**Context.** Azure's credit would have paid for about two months. Hetzner's sign-up offered only a credit card, which the developer doesn't have. Egyptian providers accept local payment, month by month. The server was measured on delivery: Ubuntu 24.04 on KVM, 4 vCPUs (AMD EPYC, x86-64), 7.6 GB of RAM and a 280 GB disk. Its address belongs to Hetzner, whose network it appears to run in, so the provider resells capacity abroad.

**Decision.**

- **Production runs on this VPS**, paid monthly, with the platform unchanged: single-node k3s, Traefik, Cloudflare Tunnel, Argo CD.
- **The host is rented by hand.** The provider has no API we use, so there is no Terraform host module for it. Ansible starts from a fresh Ubuntu server and an SSH key. Terraform still owns Cloudflare, the backup bucket and Grafana Cloud.
- **The server accepts SSH and nothing else.** The provider offers no cloud firewall by default, so UFW on the server is the only one. k3s's servicelb is disabled, because the ports it publishes skip UFW and would let visitors go around Cloudflare. NodePorts skip it too, so kube-proxy serves them on the loopback address only and Traefik's service is a ClusterIP. The Kubernetes API is reached through an SSH tunnel.
- **SSH stays open to any address**, unlike ADR-013's plan, because the developer's home address changes. In exchange only one non-root account may sign in, with a key, and fail2ban bans repeated failures.
- **The server's address stays out of Git**, so the origin isn't published next to the domain.

**Alternatives considered.**

- Azure for Students (ADR-013): free, but gone in about two months and followed by a forced move.
- Oracle Cloud or Hetzner directly: blocked by the card check.
- Vercel or a similar platform: no place for workers, RabbitMQ, Keycloak or CronJobs.

**Consequences.**

- A monthly cost replaces the credit deadline, so the Azure budget alert goes away and a missed payment becomes the risk to watch.
- A small reseller is less proven than a large cloud: the offsite backups and the rehearsed move matter more, and must work before real data is published.
- Memory is the tightest limit: 7.6 GB, with swap off. Requests stay measured.
- The distance to Egypt adds delay to pages Cloudflare hasn't cached.
