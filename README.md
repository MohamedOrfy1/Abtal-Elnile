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

`compose.yaml` runs the app's dependencies; the app itself runs on the host (build step 3).

```sh
just dev     # start everything, wait until healthy, print the URLs below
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

## Layout

| Path | What it holds |
| --- | --- |
| `app/` | The Python application: uv workspace root and all tool config (`pyproject.toml`) |
| `app/src/abtal/` | Core: `platform`, `sports` kernel, and `modules/` (each with `api`, `service`, `domain`, `repository` layers) |
| `app/plugins/` | Sport and source plug-ins, one package each (workspace members) |
| `app/tests/` | `unit`, `integration`, `contract`, `e2e` |
| `docs/` | Design documents |

Module boundaries are enforced by [import-linter](https://import-linter.readthedocs.io/) contracts in `app/pyproject.toml`.
