# Abtal El Nile — one-word commands. Run `just` to list them.
# Python tooling lives in app/ (the uv workspace root).

set shell := ["bash", "-euo", "pipefail", "-c"]

app := "app"

# List available recipes
default:
    @just --list

# Install/refresh the locked environment and git hooks
setup: sync
    uv run --directory {{app}} pre-commit install --config ../.pre-commit-config.yaml

# Sync the virtualenv from uv.lock
sync:
    uv sync --directory {{app}} --locked

# Ruff (lint + format check), mypy strict, import-linter
lint:
    uv run --directory {{app}} ruff check
    uv run --directory {{app}} ruff format --check
    uv run --directory {{app}} mypy
    uv run --directory {{app}} lint-imports

# Auto-fix lint issues and format
fmt:
    uv run --directory {{app}} ruff check --fix
    uv run --directory {{app}} ruff format

# Unit + integration tests (extra args go to pytest)
test *args:
    uv run --directory {{app}} pytest {{args}}

# Run every pre-commit hook against all files
pre-commit:
    uv run --directory {{app}} pre-commit run --all-files --config ../.pre-commit-config.yaml

# Start dependencies and the app with reload (build step 2/3)
dev:
    @echo "just dev arrives in build step 2 (compose.yaml) and step 3 (app)." >&2; exit 1

# Regenerate OpenAPI and run contract checks (build step 3+)
contracts:
    @echo "just contracts arrives once routes exist (build step 3+)." >&2; exit 1

# End-to-end tests against the compose stack (build step 8)
e2e:
    @echo "just e2e arrives with the first end-to-end slice (build step 8)." >&2; exit 1
