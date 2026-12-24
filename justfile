# Abtal El Nile — one-word commands. Run `just` to list them.
# Python tooling lives in app/ (the uv workspace root).

set shell := ["bash", "-euo", "pipefail", "-c"]

# .env (see .env.example) overrides local ports for compose and for the tests alike.
set dotenv-load

app := "app"
ansible := "uvx --from ansible-core==2.22.1"
# --all-packages everywhere: plug-ins are workspace members, not dependencies of the core, so
# adding a sport is a new folder under app/plugins/ and no core change (ADR-001).

# List available recipes
default:
    @just --list

# Install/refresh the locked environment and git hooks
setup: sync
    uv run --directory {{app}} --all-packages pre-commit install --config ../.pre-commit-config.yaml

# Sync the virtualenv from uv.lock
sync:
    uv sync --directory {{app}} --locked --all-packages

# Ruff (lint + format check), mypy strict, import-linter
lint:
    uv run --directory {{app}} --all-packages ruff check
    uv run --directory {{app}} --all-packages ruff format --check
    uv run --directory {{app}} --all-packages mypy
    uv run --directory {{app}} --all-packages lint-imports

# Auto-fix lint issues and format
fmt:
    uv run --directory {{app}} --all-packages ruff check --fix
    uv run --directory {{app}} --all-packages ruff format

# Unit + integration tests (extra args go to pytest)
test *args:
    uv run --directory {{app}} --all-packages pytest -m "not e2e" {{args}}

# Run every pre-commit hook against all files
pre-commit:
    uv run --directory {{app}} --all-packages pre-commit run --all-files --config ../.pre-commit-config.yaml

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

# Start the local stack, migrate, then the API with reload on :8000 (Ctrl+C stops the API)
dev: up migrate
    @echo "Local stack is up (credentials are local-only):"
    @echo "  Postgres     postgresql://abtal:abtal@localhost:${ABTAL_POSTGRES_PORT:-5432}/abtal"
    @echo "  RabbitMQ     amqp://abtal:abtal@localhost:${ABTAL_RABBITMQ_PORT:-5672}/abtal  (UI http://localhost:${ABTAL_RABBITMQ_UI_PORT:-15672})"
    @echo "  Redis        redis://localhost:${ABTAL_REDIS_PORT:-6379}/0"
    @echo "  Meilisearch  http://localhost:${ABTAL_MEILISEARCH_PORT:-7700}  (master key abtal-local-master-key)"
    @echo "  Keycloak     http://localhost:${ABTAL_KEYCLOAK_PORT:-8080}  (admin/admin; realm abtal: curator/curator, editor/editor)"
    @echo "  API          http://localhost:${ABTAL_HTTP_PORT:-8000}  (docs at /docs)"
    uv run --directory {{app}} --all-packages abtal api --reload

# Upgrade the local database to the latest migration
migrate:
    uv run --directory {{app}} --all-packages abtal migrate

# Autogenerate the next migration from the table definitions: just migration "add athletes"
migration message: migrate
    #!/usr/bin/env bash
    set -euo pipefail
    count=$(find {{app}}/src/abtal/migrations/versions -name 'm[0-9]*.py' | wc -l)
    rev=$(printf '%04d' $((count + 1)))
    uv run --directory {{app}} --all-packages alembic revision --autogenerate --rev-id "$rev" -m "{{message}}"

# Regenerate contracts/openapi.yaml and the frozen plug-in contract (CI fails if either is stale)
contracts:
    uv run --directory {{app}} --all-packages python tools/export_openapi.py
    uv run --directory {{app}} --all-packages python tools/export_plugin_contract.py

# Build the container image (one image for every run mode)
image tag="abtal:dev":
    docker build --tag {{tag}} {{app}}

# Build the image and check every run mode against the local stack (also run in CI)
image-check tag="abtal:dev": (image tag) up
    #!/usr/bin/env bash
    set -euo pipefail
    # The containers join the stack's network and reach its services by name.
    stack=(--network abtal
        --env ABTAL_DATABASE_URL=postgresql+asyncpg://abtal:abtal@postgres:5432/abtal
        --env ABTAL_RABBITMQ_URL=amqp://abtal:abtal@rabbitmq:5672/abtal
        --env ABTAL_REDIS_URL=redis://redis:6379/0
        --env ABTAL_MEILI_URL=http://meilisearch:7700)
    containers=()
    trap 'docker rm --force "${containers[@]}" >/dev/null 2>&1 || true' EXIT
    probe() {  # probe <mode>: start it, wait for liveness, check readiness and JSON logs
        local name="abtal-check-$1-$$"
        containers+=("$name")
        docker run --detach --name "$name" "${stack[@]}" --publish 127.0.0.1::8000 {{tag}} "$1" >/dev/null
        local port; port=$(docker port "$name" 8000/tcp | sed -n '1s/.*://p'); last_port=$port
        for _ in $(seq 30); do
            curl --fail --silent "http://127.0.0.1:$port/health/live" >/dev/null && break
            sleep 1
        done
        curl --fail --silent --show-error "http://127.0.0.1:$port/health/ready"; echo "  <- $1 ready"
        # Every line must be a JSON event (no `head`: it would SIGPIPE docker logs under pipefail).
        docker logs "$name" 2>&1 | jq --exit-status --slurp 'length > 0 and all(.[]; has("event"))' >/dev/null
        echo "$1 logs are JSON"
    }
    test "$(docker run --rm --entrypoint id {{tag}} -u)" = 10001 && echo "runs as uid 10001"
    plugins=$(docker run --rm --entrypoint python {{tag}} -c 'from abtal.sports.registry import load_registry; print(",".join(sorted(load_registry().sports)))' 2>/dev/null | tail -n1)
    test "$plugins" = "fencing,pentathlon,squash,swimming" && echo "plug-ins installed: $plugins"
    sources=$(docker run --rm --entrypoint python {{tag}} -c 'from abtal.sports.registry import load_registry; print(",".join(sorted(load_registry().sources)))' 2>/dev/null | tail -n1)
    test "$sources" = "uipm,wikipedia_squash" && echo "source plug-ins installed: $sources"
    docker run --rm "${stack[@]}" {{tag}} migrate >/dev/null && echo "migrate ran against the stack"
    docker run --rm "${stack[@]}" {{tag}} reindex >/dev/null && echo "reindex rebuilt the search index"
    probe api
    curl --fail --silent --output /dev/null "http://127.0.0.1:$last_port/console/static/htmx-2.0.4.min.js" && echo "console static files shipped"
    curl --fail --silent "http://127.0.0.1:$last_port/" | grep -q 'lang="ar" dir="rtl"' && curl --fail --silent --output /dev/null "http://127.0.0.1:$last_port/static/site.css" && echo "public site served in Arabic, with its stylesheet"
    test "$(curl --silent --output /dev/null --write-out '%{http_code}' "http://127.0.0.1:$last_port/console/sign-in")" = 303 && echo "console sign-in redirects to Keycloak (state kept in Redis)"
    probe worker
    probe relay
    status=0; docker run --rm {{tag}} adapter no-such-source >/dev/null 2>&1 || status=$?
    test "$status" -eq 2 && echo "adapter with an unknown source exits 2"
    status=0; docker run --rm {{tag}} adapter wikipedia_squash >/dev/null 2>&1 || status=$?
    test "$status" -eq 3 && echo "adapter without a contact exits 3 (nothing fetched)"

# Validate every deploy/ kustomization (kubeconform + CRD schemas) and dry-run seal.sh
manifests:
    #!/usr/bin/env bash
    set -euo pipefail
    crds='https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{"{{"}}.Group{{"}}"}}/{{"{{"}}.ResourceKind{{"}}"}}_{{"{{"}}.ResourceAPIVersion{{"}}"}}.json'
    for dir in deploy/bootstrap deploy/platform deploy/secrets deploy/app/overlays/prod; do
        echo "== $dir"
        kubectl kustomize "$dir" | kubeconform -strict -summary -kubernetes-version 1.36.7 \
            -schema-location default -schema-location "$crds"
    done
    work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
    cp -R deploy/secrets "$work/secrets"
    sed 's/=$/=ci-test-value/' deploy/secrets/prod.env.example > "$work/secrets/prod.env"
    SEAL_CMD=cat bash "$work/secrets/seal.sh" >/dev/null
    test "$(kubectl kustomize "$work/secrets" | grep -c '^kind: Secret')" -eq 9 && echo "seal.sh writes 9 secrets"

# Run a server playbook, e.g. `just server k3s` or `just server hardening --check --diff`
server playbook *args: _ansible-collections
    cd infra/ansible && {{ansible}} ansible-playbook {{playbook}}.yml {{args}}

# Run Terraform for Cloudflare with the token from ~/.abtal/cloudflare.env, e.g. `just tf plan`.
# It runs from the official image, so it needs only Docker; the version matches CI.
tf *args:
    source ~/.abtal/cloudflare.env && docker run --rm -it -v "$PWD/infra/terraform/cloudflare":/w -w /w \
        -e CLOUDFLARE_API_TOKEN hashicorp/terraform:1.17.3 {{args}}

# Lint the server playbooks (syntax included)
server-lint: _ansible-collections
    cd infra/ansible && uvx --from ansible-lint==26.11.1 --with ansible-core==2.22.1 ansible-lint --offline --profile production

_ansible-collections:
    cd infra/ansible && {{ansible}} ansible-galaxy collection install -r requirements.yml >/dev/null

# End-to-end tests against the local stack, started if needed (extra args go to pytest)
e2e *args: up
    uv run --directory {{app}} --all-packages pytest tests/e2e -m e2e --no-cov {{args}}
