# Abtal El Nile — one-word commands. Run `just` to list them.
# Python tooling lives in app/ (the uv workspace root).

set shell := ["bash", "-euo", "pipefail", "-c"]

# .env (see .env.example) overrides local ports for compose and for the tests alike.
set dotenv-load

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
    uv run --directory {{app}} pytest -m "not e2e" {{args}}

# Run every pre-commit hook against all files
pre-commit:
    uv run --directory {{app}} pre-commit run --all-files --config ../.pre-commit-config.yaml

# ---------------------------------------------------------------- local stack (compose.yaml)

# Start the local stack and wait until every service is healthy
up:
    docker compose up --detach --wait --wait-timeout 300

# Stop the local stack, keeping its data
down:
    docker compose down

# Stop the local stack and delete its data (the Keycloak realm is re-imported on the next `up`)
[confirm("Delete all local Postgres, RabbitMQ and Meilisearch data? [y/N]")]
reset:
    docker compose down --volumes --remove-orphans

# Show the local stack's services and their health
ps:
    docker compose ps

# Follow local stack logs (all services, or the ones named)
logs *services:
    docker compose logs --follow {{services}}

# Start the local stack and print where everything is (the app joins in build step 3)
dev: up
    @echo "Local stack is up (credentials are local-only):"
    @echo "  Postgres     postgresql://abtal:abtal@localhost:${ABTAL_POSTGRES_PORT:-5432}/abtal"
    @echo "  RabbitMQ     amqp://abtal:abtal@localhost:${ABTAL_RABBITMQ_PORT:-5672}/abtal  (UI http://localhost:${ABTAL_RABBITMQ_UI_PORT:-15672})"
    @echo "  Redis        redis://localhost:${ABTAL_REDIS_PORT:-6379}/0"
    @echo "  Meilisearch  http://localhost:${ABTAL_MEILISEARCH_PORT:-7700}  (master key abtal-local-master-key)"
    @echo "  Keycloak     http://localhost:${ABTAL_KEYCLOAK_PORT:-8080}  (admin/admin; realm abtal: curator/curator, editor/editor)"
    @echo "The app joins \`just dev\` in build step 3."

# Regenerate OpenAPI and run contract checks (build step 3+)
contracts:
    @echo "just contracts arrives once routes exist (build step 3+)." >&2; exit 1

# End-to-end tests against the local stack, started if needed (extra args go to pytest)
e2e *args: up
    uv run --directory {{app}} pytest tests/e2e -m e2e --no-cov {{args}}
