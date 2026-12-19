# Builds the engine gate (docs/architecture/07-sandbox.md) from source. Run from the repository root:
#   docker build -f backend/engine-gate.Dockerfile .
# compose.yaml (service docker-gate) and CapRover (captain-definition-docker-gate) both build this file. The gate needs
# only the standard library. Base images are pinned by digest; dependabot proposes new digests.
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The digest fixes the base; Debian's security fixes since it was built are applied on top.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/drover/__init__.py drover/
COPY backend/drover/engine_gate/ drover/engine_gate/
USER 1654:1654
EXPOSE 2375
ENTRYPOINT ["python", "-m", "drover.engine_gate"]
