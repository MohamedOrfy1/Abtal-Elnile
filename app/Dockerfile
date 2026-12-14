# syntax=docker/dockerfile:1
# One image, three run modes (ADR-001): `abtal api` (default), `abtal worker`, `abtal adapter <source>`.
# Build context is app/:  docker build --tag abtal app   (or `just image`)

ARG PYTHON_IMAGE=python:3.13.18-slim-trixie

# ---------------------------------------------------------------- build: locked venv in /opt/venv
FROM ${PYTHON_IMAGE} AS build
COPY --from=astral/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /build

# Dependencies first, in their own layer, so a code change does not reinstall them. The plug-ins'
# folder is mounted so uv can read their pyproject.toml files; their code installs below.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=plugins,target=plugins \
    uv sync --locked --no-dev --all-packages --no-install-workspace

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --all-packages --no-editable

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE}
# Debian's security fixes, applied at build time (the release scan fails on fixable ones), and no
# pip: the app runs from /opt/venv and never installs anything, and pip's vendored copies of
# urllib3, msgpack and setuptools would only be more to patch.
RUN apt-get update \
 && apt-get upgrade --yes --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall --yes --quiet setuptools wheel pip \
 && groupadd --system --gid 10001 abtal \
 && useradd --system --uid 10001 --gid abtal --no-create-home --shell /usr/sbin/nologin abtal
COPY --from=build /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ABTAL_HTTP_HOST=0.0.0.0
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["abtal"]
CMD ["api"]
