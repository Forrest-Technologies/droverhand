# Builds the Claude runner (docs/adr/0040) from source. Run from the repository root:
#   docker build -f backend/claude-runner.Dockerfile .
# compose.yaml (service claude-runner) and CapRover (captain-definition-claude-runner) both build this file.
# Base images are pinned by digest; dependabot proposes new digests.
FROM astral/uv:0.9.28@sha256:59240a65d6b57e6c507429b45f01b8f2c7c0bbeee0fb697c41a39c6a8e3a4cfb AS uv
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The digest fixes the base; Debian's security fixes since it was built are applied on top.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM python AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-build --no-cache --python /usr/local/bin/python

# The provider's command line tool is not in this image. The runner installs it with the provider's own installer into
# the /opt/claude volume at the first Claude sign-in.
FROM python AS claude-runner
COPY --from=dependencies /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
# curl fetches the installer; ca-certificates lets it and the tool check the provider's certificates. Debian serves
# only the current build of each package, so an exact pin breaks the build when it moves.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 1654 -g 1654 -m 0700 /opt/claude /var/lib/claude-runner/profiles
COPY --chmod=0755 backend/install-claude.sh /usr/local/bin/install-claude
COPY backend/drover/__init__.py drover/
COPY backend/drover/claude_runner/ drover/claude_runner/
ENV HOME=/opt/claude CLAUDE_CODE_VERSION=2.1.332
USER 1654:1654
EXPOSE 8080
ENTRYPOINT ["python", "-m", "drover.claude_runner"]
