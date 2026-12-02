# syntax=docker/dockerfile:1
# One image for both services; docker-compose.yml picks the command.

# --- Build stage: install the locked dependencies and the project into /app/.venv. ---
FROM python:3.12-slim AS builder

# A pinned uv binary, copied in; it never reaches the final image.
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first, so a code change doesn't invalidate this layer. README.md is part
# of the package metadata. The uv cache lives in a BuildKit cache mount, not a layer.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY app ./app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# --- Final stage: Python, the venv and the code. No uv, no compilers, no caches. ---
FROM python:3.12-slim

# Marks this app's images, so a deploy can prune its own old builds and never another
# app's images on a shared server (deploy/RUNBOOK.md step j).
LABEL org.agentack.app="agentack"

# Unprivileged runtime user. /data and its subfolders are created here and owned by it,
# so a fresh named volume copies that ownership on first use.
RUN groupadd --gid 10001 agentack \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin agentack \
    && mkdir -p /data/sites /data/slugs \
    && chown -R 10001:10001 /data

WORKDIR /app

# The venv points at /app for the (editable) project, so app/ goes to /app/app.
# Both stay owned by root: the service user can't modify its own code.
COPY --from=builder /app/.venv /app/.venv
COPY app ./app

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AGENTACK_DATA_DIR=/data

# AGENTACK_ADMIN_TIMEZONE needs time zone data in the image's Python (the tzdata package,
# from uv.lock): the build fails here if a zone can't be loaded.
RUN python -c "import zoneinfo; zoneinfo.ZoneInfo('Europe/Berlin')"

USER 10001:10001
EXPOSE 8000 8001
# No CMD here: docker-compose.yml sets the command for each service.
