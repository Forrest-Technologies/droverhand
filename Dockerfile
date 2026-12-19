# Builds the Python server from source. Run from the repository root. Nothing here is published as an image
# (docs/adr/0009). Base images are pinned by digest; dependabot proposes new digests.
#
# compose.yaml builds the targets it needs (api, worker). A platform that builds this file with no target, such as
# CapRover through captain-definition, gets the last stage, platform: the API and the worker in one container, after
# the one-time upgrade from the .NET server (docs/platform-deploy.md). The Claude runner and the engine gate have their
# own files beside the backend: backend/claude-runner.Dockerfile and backend/engine-gate.Dockerfile.
FROM astral/uv:0.9.28@sha256:59240a65d6b57e6c507429b45f01b8f2c7c0bbeee0fb697c41a39c6a8e3a4cfb AS uv
# The PostgreSQL image compose.yaml runs. Only its package source and signing key are used, so the platform image's
# backup tools are the same major version as the database (17).
FROM pgvector/pgvector:0.8.2-pg17-bookworm@sha256:feb68f4f15446397d8cac7f4fe48fe4586de83160d1fc48b46283312d1a33966 AS postgres
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The digest fixes the base; Debian's security fixes since it was built are applied on top, so
# every image ships them (the image scan fails on a fixed High otherwise).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app

# The browser client, when the repository holds it (client/, the shared React Native app). Its package.json names
# the build as a "build:browser" script that writes client/dist/browser. Without client/ or that script nothing is
# built, and the server answers 404 at / (drover/web.py). A failing build fails the image.
FROM node:26-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214 AS web
WORKDIR /src
# The pattern matches nothing when client/ is absent; pyproject.toml is always there, so the copy still succeeds.
COPY backend/pyproject.toml clien[t] client/
RUN install -d /web \
    && if [ -f client/package.json ] \
        && node -e 'process.exit(require("./client/package.json").scripts?.["build:browser"] ? 0 : 1)'; then \
        npm ci --prefix client --ignore-scripts --no-audit --no-fund \
        && npm run --prefix client build:browser \
        && cp -R client/dist/browser/. /web/; \
    fi

FROM python AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-build --no-cache --python /usr/local/bin/python

# The live avatar media stack, for the image that serves calls only.
FROM python AS media-dependencies
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --extra media --no-install-project --no-build --no-cache --python /usr/local/bin/python

# OpenH264 (BSD-2-Clause) decodes avatar video. It is built from its pinned source and kept a
# separate library: docs/architecture/05-dependencies.md says why, and what that means for patents.
FROM python AS openh264
# Debian serves only the current build of each package, so an exact pin breaks the build when it moves. The base
# image is pinned by digest, and these build tools stay out of every runtime image.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git g++ make nasm \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 backend/build-openh264.sh /usr/local/bin/build-openh264
RUN build-openh264 /opt/openh264

FROM python AS runtime
COPY --from=dependencies /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

FROM runtime AS server
RUN install -d -o 1654 -g 1654 -m 0700 /var/lib/drover/files /run/drover
COPY backend/drover/ drover/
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
COPY backend/drover/ drover/
COPY --from=web /web /app/web
ENV PATH="/app/.venv/bin:$PATH" DROVER_BIND=0.0.0.0 Files__Root=/var/lib/drover/files \
    DROVER_OPENH264_LIBRARY=/usr/local/lib/libopenh264.so.8 NativeClient__Path=/app/web
USER 1654:1654
EXPOSE 8080
ENTRYPOINT ["python", "-m", "drover"]

# One container for a platform with no compose file: drover.standalone backs up and converts a .NET database once
# (drover/upgrade/backup.sh with the PostgreSQL 17 tools below), then runs the API and the worker. The key, file and
# backup folders are made here, owned by the server's account, so a new volume mounted on each starts out writable.
FROM api AS platform
USER 0:0
COPY --from=postgres /etc/apt/sources.list.d/pgdg.list /etc/apt/sources.list.d/pgdg.list
COPY --from=postgres /usr/local/share/keyrings/postgres.gpg.asc /usr/local/share/keyrings/postgres.gpg.asc
# Unpinned for the reason the openh264 stage gives; the source list limits it to PostgreSQL 17.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 1654 -g 1654 -m 0700 /var/lib/drover/keys /var/lib/drover/upgrade-backup
ENV PATH="/usr/lib/postgresql/17/bin:$PATH"
USER 1654:1654
ENTRYPOINT ["python", "-m", "drover.standalone"]
