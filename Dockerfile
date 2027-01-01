# syntax=docker/dockerfile:1.7
# One Python image per service (UID 10001, exec-form CMDs, no dev extras).
# Build one target: docker build --target api --build-arg GIT_SHA=$(git rev-parse HEAD) -t local/api .
# Targets: api, worker, mcp-ledger, mcp-vendor, mcp-docs, jobs.

# Pinned by digest. Digest resolved from the tag python:3.12-slim on 2026-12-30
# (docker buildx imagetools inspect python:3.12-slim). Bump both together.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install the package as root from a throwaway bind mount: nothing from the source tree stays
# in the image, and no build/ or egg-info directory leaks into /app.
RUN --mount=type=bind,source=.,target=/src,rw \
    cd /src && pip install --no-cache-dir .

# After the install layer, so a new commit does not invalidate the pip layer.
ARG GIT_SHA=unknown
ENV APP_GIT_SHA=$GIT_SHA
LABEL org.opencontainers.image.source="https://github.com/Godson90/data-analyst"

# WORKDIR before USER so /app stays root-owned (read-only to the service user).
WORKDIR /app
USER 10001:10001

FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "api.main:prod_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]

FROM base AS worker
# Reads DATABASE_URL itself (agents.worker.main); exec form has no shell to expand it.
CMD ["python", "-m", "agents.worker"]

FROM base AS mcp-ledger
ENV MCP_BIND_HOST=0.0.0.0
EXPOSE 8080
CMD ["python", "-m", "mcp_servers.ledger", "--port", "8080"]

FROM base AS mcp-vendor
ENV MCP_BIND_HOST=0.0.0.0
EXPOSE 8080
CMD ["python", "-m", "mcp_servers.vendor", "--port", "8080"]

FROM base AS mcp-docs
ENV MCP_BIND_HOST=0.0.0.0
EXPOSE 8080
CMD ["python", "-m", "mcp_servers.docs", "--port", "8080"]

# No default CMD: the Container Apps job supplies
# `python -m scripts.bootstrap_db ...` or `python -m scripts.pilot_load ...`.
FROM base AS jobs
