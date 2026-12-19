# Build from backend/. Only the API and worker need PostgreSQL or a vault.
FROM astral/uv:0.9.28@sha256:59240a65d6b57e6c507429b45f01b8f2c7c0bbeee0fb697c41a39c6a8e3a4cfb AS uv
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The digest fixes the base; Debian's security fixes since it was built are applied on top, so
# every image ships them (the image scan fails on a fixed High otherwise).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM python AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-build --no-cache --python /usr/local/bin/python

# The live avatar media stack, for the image that serves calls only.
FROM python AS media-dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --extra media --no-install-project --no-build --no-cache --python /usr/local/bin/python

# OpenH264 (BSD-2-Clause) decodes avatar video. It is built from its pinned source and kept a
# separate library: docs/architecture/05-dependencies.md says why, and what that means for patents.
FROM python AS openh264
# Debian serves only the current build of each package, so an exact pin breaks the build when it moves. The base
# image is pinned by digest, and these build tools stay out of every runtime image.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git g++ make nasm \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 build-openh264.sh /usr/local/bin/build-openh264
RUN build-openh264 /opt/openh264

FROM python AS engine-gate
COPY drover/__init__.py drover/
COPY drover/engine_gate/ drover/engine_gate/
USER 1654:1654
EXPOSE 2375
ENTRYPOINT ["python", "-m", "drover.engine_gate"]

FROM python AS runtime
COPY --from=dependencies /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

FROM runtime AS claude-runner
# curl fetches the installer; ca-certificates lets it and the tool check the provider's certificates. Unpinned for
# the reason the openh264 stage gives.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 1654 -g 1654 -m 0700 /opt/claude /var/lib/claude-runner/profiles
COPY --chmod=0755 install-claude.sh /usr/local/bin/install-claude
COPY drover/__init__.py drover/
COPY drover/claude_runner/ drover/claude_runner/
ENV HOME=/opt/claude CLAUDE_CODE_VERSION=2.1.332
USER 1654:1654
EXPOSE 8080
ENTRYPOINT ["python", "-m", "drover.claude_runner"]

FROM runtime AS server
RUN install -d -o 1654 -g 1654 -m 0700 /var/lib/drover/files /run/drover
COPY drover/ drover/
ENV DROVER_BIND=0.0.0.0 Files__Root=/var/lib/drover/files
USER 1654:1654
ENTRYPOINT ["python", "-m", "drover"]

FROM server AS worker
CMD ["--worker"]

# The API serves calls, so it alone carries the media stack.
FROM python AS api
COPY --from=media-dependencies /app/.venv /app/.venv
COPY --from=openh264 /opt/openh264/lib/libopenh264.so.8 /usr/local/lib/libopenh264.so.8
COPY --from=openh264 /opt/openh264/share/licenses/openh264/LICENSE /usr/share/licenses/openh264/LICENSE
RUN install -d -o 1654 -g 1654 -m 0700 /var/lib/drover/files /run/drover
COPY drover/ drover/
ENV PATH="/app/.venv/bin:$PATH" DROVER_BIND=0.0.0.0 Files__Root=/var/lib/drover/files \
    DROVER_OPENH264_LIBRARY=/usr/local/lib/libopenh264.so.8
USER 1654:1654
EXPOSE 8080
ENTRYPOINT ["python", "-m", "drover"]
