# The base image for Docker sandboxes (docs/architecture/07-sandbox.md). It is built on the operator's machine by
# `docker compose build sandbox-image` and never pulled from a registry. The base is pinned by digest.
#
# A sandbox runs as `user` with a read-only root, so everything a bot installs or writes goes to its home folder
# (a volume) or to /tmp. The tools here are the ones the conformance suite and the sandbox's own scripts call.

FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e

# Packages come from the digest-pinned base's own release, so a version pin for each would only age.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        findutils \
        git \
        procps \
        python3 \
        python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /home/user --shell /bin/bash --uid 1000 user

USER 1000:1000
WORKDIR /home/user

CMD ["sleep", "infinity"]
