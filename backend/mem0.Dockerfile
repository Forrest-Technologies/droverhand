# Builds the memory service (docs/adr/0072) from source. Run from the repository root:
#   docker build -f backend/mem0.Dockerfile .
# compose.yaml (service mem0) and CapRover (captain-definition-mem0) both build this file.
# Base images are pinned by digest; dependabot proposes new digests.
FROM astral/uv:0.9.28@sha256:59240a65d6b57e6c507429b45f01b8f2c7c0bbeee0fb697c41a39c6a8e3a4cfb AS uv
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The digest fixes the base; Debian's security fixes since it was built are applied on top.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM python AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/mem0/pyproject.toml backend/mem0/uv.lock ./
RUN uv sync --locked --no-dev --no-build --no-cache --compile-bytecode --python /usr/local/bin/python

FROM python AS mem0
COPY --from=dependencies /app/.venv /app/.venv
COPY backend/mem0/memory_server/ memory_server/
# Mem0 makes MEM0_DIR when it starts and keeps nothing in it. Give the container a writable /tmp.
ENV PATH="/app/.venv/bin:$PATH" HOME=/tmp MEM0_DIR=/tmp/mem0 MEM0_TELEMETRY=false MEMORY_BIND=0.0.0.0
USER 1654:1654
EXPOSE 8000
ENTRYPOINT ["python", "-m", "memory_server"]
