# syntax=docker/dockerfile:1

# Base images are build args so they can point at an internal mirror.
ARG PYTHON_IMAGE=python:3.13-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:latest

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder

# Optional: set to an internal PyPI mirror via --build-arg UV_DEFAULT_INDEX=...
ARG UV_DEFAULT_INDEX

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first so this layer is cached across source changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM ${PYTHON_IMAGE}

# openssh-client is required for connections that use [ssh_tunnel].
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 mcp \
    && useradd --uid 10001 --gid mcp --create-home --home-dir /home/mcp mcp

COPY --from=builder /app/.venv /app/.venv

# The default config path is relative to the source tree, which does not exist
# in an installed image. Mount connections.toml at this path.
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    MYSQL_MCP_CONFIG=/config/connections.toml

USER mcp
WORKDIR /home/mcp

# MCP over stdio. Run with `docker run -i` (no TTY) or through ToolHive.
ENTRYPOINT ["mysql-mcp"]
