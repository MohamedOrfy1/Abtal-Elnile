# Abtal El Nile (أبطال النيل)

A bilingual (Arabic/English) platform for Egyptian athletes: profiles, results, rankings and national records for fans and media.

Design documents live in [`docs/`](docs/): the PRD, architecture decisions (ADRs), domain model, API contracts and the infrastructure plan.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) 0.9 or newer (it installs Python 3.13 for you)
- [just](https://just.systems/)

## Getting started

```sh
just setup   # sync the locked environment and install git hooks
just lint    # ruff, mypy (strict), import-linter
just test    # pytest with coverage
```

Run `just` to list every command.

## Layout

| Path | What it holds |
| --- | --- |
| `app/` | The Python application: uv workspace root and all tool config (`pyproject.toml`) |
| `app/src/abtal/` | Core: `platform`, `sports` kernel, and `modules/` (each with `api`, `service`, `domain`, `repository` layers) |
| `app/plugins/` | Sport and source plug-ins, one package each (workspace members) |
| `app/tests/` | `unit`, `integration`, `contract`, `e2e` |
| `docs/` | Design documents |

Module boundaries are enforced by [import-linter](https://import-linter.readthedocs.io/) contracts in `app/pyproject.toml`.
