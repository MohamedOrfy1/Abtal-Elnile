# Abtal El Nile (أبطال النيل)

A bilingual (Arabic/English) platform for Egyptian athletes across sports: profiles, results, rankings and national records for fans and media. Built as a CV project, so architecture quality, tests and documentation matter as much as features.

Full design docs live in `docs/` (exported from Claude Docs): the Vision & PRD, Architecture & ADRs, Domain Model & Schema, API & Contracts, and Infrastructure & Delivery Plan, plus `design-system.md` (exported from the design system artifact). Read the relevant one before changing an area. If code and docs disagree, stop and ask.

## Scope (v1)
- Sports: squash, swimming, fencing, modern pentathlon. Fencing replaced weightlifting at build step 15 (PRD, "Sources checked").
- Users: fans and media (read-only, no accounts); curators and editors (internal, sign in via Keycloak).
- Data comes from public sources via source adapters or CSV import, always through curator review. Nothing is published without an editor. The first source is Wikipedia's PSA season pages for squash; SquashInfo, World Aquatics and PSA were dropped because their terms forbid automated access (PRD, "Sources checked").

## Architecture (accepted ADRs, do not change without a new ADR)
- Modular monolith with a microkernel core (ADR-001). Sports and sources are plug-ins in `app/plugins/`, discovered via Python entry points, validated at startup.
- Plug-ins are pure: no DB access, no network (except `SourcePlugin.fetch` through the runner's polite client). The core does all I/O.
- Results: shared relational columns + `payload` JSONB + `schema_version`, validated by the sport plug-in's JSON Schema (ADR-002).
- Python 3.13, FastAPI, Pydantic v2, async SQLAlchemy 2.0, Alembic (ADR-003). HTMX + Jinja2 frontend, no JS framework (ADR-004). Every page follows the project's design system, `docs/design-system.md` (Flag Red accent, Changa and IBM Plex Sans Arabic, no shadows or gradients, nothing animates in a loop, Arabic right-to-left and English): read it, including its "Notes for this codebase", before writing templates or CSS.
- Transactional outbox → relay → RabbitMQ → idempotent consumers with an `inbox` table, DLQs (ADR-005).
- Meilisearch for search with our own Arabic name normalizer (ADR-006).
- Source adapters run as Kubernetes CronJobs (ADR-007).
- Production: single-node k3s, Cloudflare Tunnel, Ansible + Terraform, Argo CD GitOps (ADR-008), on one VM that can move between providers (ADR-013), now a monthly EngHosting VPS rented by hand (ADR-014). The server's address never goes in Git. Images build for arm64 and amd64. Memory budget is 8 GB: keep resource requests small and measured.
- Postgres via CloudNativePG, WAL backups to Cloudflare R2 (ADR-009). Keycloak OIDC for curators (ADR-010). OpenTelemetry → Grafana Cloud (ADR-011).

## Module rules
- Modules: `athletes`, `competitions`, `curation`, `rankings`, `search`, `public_api`, plus the `sports` kernel and `platform` (db, unit of work, outbox, inbox, auth, telemetry).
- Layers inside a module: `api` → `service` → `domain` ← `repository`. Domain code imports nothing from FastAPI or SQLAlchemy.
- A module calls only public service interfaces of lower layers. Same-layer modules share IDs, not calls. import-linter enforces this; never weaken its contracts to make code pass.

## Invariants (never break these)
- Published results are immutable. Corrections insert a new row with `supersedes_id`; old row becomes `superseded`.
- Every state change that other modules care about writes its outbox event in the same transaction (use the unit-of-work helper).
- Every consumer checks `inbox` for `event_id` in the same transaction as its writes.
- Ingestion is idempotent: unique `staged_result.external_key` and unique (`source_key`, `external_id`).
- Whoever entered a staged result cannot verify it. Only `editor` can publish, correct, retract, merge.
- `audit_log` is append-only.
- No date of birth on public pages for athletes under 18.
- Migrations are expand-only per release (expand, deploy, then contract in a later release).

## Conventions
- IDs: UUIDv7. Timestamps UTC ISO 8601. Durations as integer milliseconds (`time_ms`).
- JSON fields `snake_case`. Names always have `_ar` and `_en` variants.
- Errors: RFC 9457 problem details with `trace_id`.
- Events: `<aggregate>.<past_tense_verb>.v<N>`, envelope `event_id, event_type, occurred_at, actor, trace_context, payload`. Breaking change = new version name.
- Public API under `/v1`, curation API under `/curation/v1`. OpenAPI exported to `contracts/openapi.yaml`; regenerate it when routes change.
- Type hints everywhere; mypy strict must pass. Ruff for lint and format.

## Commands
- `just dev` — start dependencies (compose) and the app with reload
- `just up` / `just down` / `just reset` — start (wait for healthy), stop, or wipe the compose stack
- `just migrate` / `just migration "<message>"` — upgrade the local database / autogenerate the next migration
- `just test` — unit + integration (Testcontainers)
- `just lint` — ruff, mypy, import-linter
- `just contracts` — regenerate OpenAPI and run contract checks
- `just server <playbook>` / `just server-lint` — run an Ansible playbook against the server (`infra/ansible/README.md`) / lint them
- `just e2e` — end-to-end against the compose stack
- `just image-check` — build the image and smoke-test the api, worker and adapter run modes

## Testing
- Unit tests for domain and plug-ins; integration tests with real Postgres and RabbitMQ (Testcontainers), never mocks for the database.
- Every plug-in must pass the shared contract suite in `tests/contract/plugins/` and ship its fixtures through an `abtal.contract_fixtures` entry point (`abtal.sports.testkit`).
- Coverage targets: 90% domain and plug-ins, 80% overall.
- Write or update tests in the same change as the code. Run `just lint` and `just test` before saying a task is done.

## Build order (current plan)
1. Repo skeleton: uv workspace, pyproject (ruff, mypy strict, pytest, import-linter), pre-commit, justfile, CI with lint.
2. Local stack: compose.yaml with Postgres, RabbitMQ, Redis, Meilisearch, Keycloak.
3. App skeleton: settings, structured logging, OpenTelemetry, /health, entry points api|worker|adapter, Dockerfile.
4. Platform core: async SQLAlchemy, unit of work, outbox, inbox, relay, consumer base; Alembic baseline; `relay` and `migrate` run modes; integration tests.
5. Sports kernel: plug-in protocols, registry, startup checks, contract suite.
6. Squash and swimming plug-ins (shape the contract before freezing it).
7. Athletes and competitions modules.
8. Curation first slice: CSV import → match → verify → publish → outbox event.
9. Rankings and records: consumers rebuild national rankings and records from published results.
10. Corrections and retractions: superseding results, retracting with a reason, their events.
11. Fetching: the adapter runner and the first source plug-in. Check the source's terms of use and robots.txt first; drop any source that forbids automated access.
12. Curator console (HTMX): upload, review queue, match, verify, publish; browser sign-in through Keycloak.
13. Public API (`/v1`) and search (Meilisearch with our Arabic normalizer).
14. Public pages (HTMX): search, athlete profile, rankings, records.
15. Fencing and pentathlon plug-ins, pentathlon with the UIPM source; freeze plug-in contract v1.
15d. Curator bulk actions: create athletes from source IDs, approve all (US-15b), keeping four eyes per row.
15e. The UIPM source: a source's parse may yield links to follow (additive to contract v1).
16. Production on one host-portable VM, now an EngHosting VPS (ADR-013, ADR-014): multi-arch images, Terraform (Cloudflare, backup bucket, Grafana), Ansible, k3s, Argo CD, Cloudflare Tunnel; load and chaos tests.

Work one step per branch and pull request. Keep commits small and descriptive.
