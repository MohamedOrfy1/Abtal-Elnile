# Abtal El Nile (أبطال النيل)

A bilingual (Arabic/English) platform for Egyptian athletes: profiles, results, rankings and national records for fans and media.

Design documents live in [`docs/`](docs/): the PRD, architecture decisions (ADRs), domain model, API contracts and the infrastructure plan.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) 0.9 or newer (it installs Python 3.13 for you)
- [just](https://just.systems/)
- Docker with Compose v2 (Docker Desktop, OrbStack or Colima), for the local stack

## Getting started

```sh
just setup   # sync the locked environment and install git hooks
just lint    # ruff, mypy (strict), import-linter
just test    # pytest with coverage
```

Run `just` to list every command.

## Local stack

`compose.yaml` runs the app's dependencies; the app itself runs on the host with reload.

```sh
just dev     # start the stack, wait until healthy, then run the API on :8000 with reload
just e2e     # smoke tests against the running stack
just ps      # status and health
just logs keycloak
just down    # stop, keeping data
just reset   # stop and delete all local data (asks first)
```

| Service | Address | Local credentials |
| --- | --- | --- |
| Postgres 17 | `localhost:5432`, databases `abtal` and `keycloak` | `abtal` / `abtal` |
| RabbitMQ 4 | `amqp://localhost:5672/abtal`, UI at http://localhost:15672 | `abtal` / `abtal` |
| Redis 8 | `localhost:6379` (cache only, not persisted) | none |
| Meilisearch | http://localhost:7700 | master key `abtal-local-master-key` |
| Keycloak 26 | http://localhost:8080, realm `abtal` | admin console `admin` / `admin` |

The `abtal` realm is imported from `compose/keycloak/abtal-realm.json` on first start:

- Realm roles `curator` and `editor`; `editor` includes `curator`.
- Users `curator` / `curator` and `editor` / `editor`.
- Client `abtal-web` for the app's sign-in (authorization code flow, PKCE required, redirects to `http://localhost:8000`).
- Client `abtal-dev`, local only, which allows the password grant so scripts and tests can get tokens without a browser.
- Access tokens carry the roles in `realm_access.roles` and the audience `abtal-api`.

The realm is only imported into an empty database, so run `just reset` after editing the file. TOTP for editors (ADR-010) is enforced in the production realm, not locally.

All ports bind to `127.0.0.1`. If one clashes with something on your machine, copy `.env.example` to `.env` and change it; compose and `just` both read that file. Memory limits match the production cluster plan, so a service that outgrows its budget fails here first.

## The app

One image, three run modes (ADR-001):

| Command | What it runs | Health endpoints |
| --- | --- | --- |
| `abtal api [--reload]` | Public API (`/v1`), curation API (`/curation/v1`), web pages | `/health/live`, `/health/ready` |
| `abtal worker` | Event consumers and the outbox relay (build step 4) | same, on its own port |
| `abtal adapter <source>` | One run of a source plug-in, for its Kubernetes CronJob | none (a Job) |

Locally, `uv run --directory app abtal worker --port 8001` runs the worker next to the API.

Settings come from environment variables (`.env` is loaded by `just`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ABTAL_ENVIRONMENT` | `local` | `local`, `ci` or `production`; tags telemetry |
| `ABTAL_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `ABTAL_LOG_FORMAT` | `auto` | `console`, `json`, or `auto`: console on a terminal, JSON otherwise |
| `ABTAL_HTTP_HOST`, `ABTAL_HTTP_PORT` | `127.0.0.1`, `8000` | Where `api` and `worker` listen; the image sets `0.0.0.0` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | OpenTelemetry Collector (OTLP/HTTP); unset means spans are recorded but not exported |

What every HTTP process does:

- **Logs**: one structured line per event on stdout (JSON in containers), with `trace_id` and `span_id` when inside a request or job. One access-log line per request; health probes are not logged.
- **Tracing**: OpenTelemetry spans for every request except probes; each response carries `X-Trace-Id`.
- **Errors**: RFC 9457 problem details (`application/problem+json`) with `trace_id`; validation errors list JSON pointers. Unhandled errors never leak internals.
- **Readiness**: `/health/ready` runs registered checks concurrently with a 2 s limit each and answers 503 if any fails. Liveness never checks dependencies.

```sh
just contracts     # regenerate contracts/openapi.yaml from the routes (CI fails if it is stale)
just image         # build the image
just image-check   # build it, then check api and worker probes, JSON logs, non-root user, adapter exit code
```

## Layout

| Path | What it holds |
| --- | --- |
| `app/` | The Python application: uv workspace root and all tool config (`pyproject.toml`) |
| `app/src/abtal/` | `main` (CLI), `app` (API process), `workers`, `adapter_runner`; `platform` (settings, logging, telemetry, HTTP base), `sports` kernel, and `modules/` (each with `api`, `service`, `domain`, `repository` layers) |
| `app/tools/` | Developer tooling, not shipped in the image (OpenAPI export) |
| `app/Dockerfile` | The one image for all run modes |
| `contracts/` | Generated OpenAPI spec (`just contracts`) |
| `app/plugins/` | Sport and source plug-ins, one package each (workspace members) |
| `app/tests/` | `unit`, `integration`, `contract`, `e2e` |
| `docs/` | Design documents |

Module boundaries are enforced by [import-linter](https://import-linter.readthedocs.io/) contracts in `app/pyproject.toml`.
