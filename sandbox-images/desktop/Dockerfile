# The desktop image for sandboxes with a screen (docs/architecture/07-sandbox.md, "Computer use"). It is the base image
# (sandbox-images/base) plus a display server, a minimal desktop session and the programs the computer tools call.
# The operator builds it on their own machine: `docker compose build sandbox-desktop-image` for Docker sandboxes, or as
# a template in their own E2B account (sandbox-images/README.md). Nothing is pulled from a registry at run time.
# Debian packages come from the pinned base's own release; the toolchains from outside Debian are pinned by version
# and checksum below.
#
# Notable programs installed:
#   Display and session  Xvfb (the display server), xfce4-session, xfwm4 (window manager), xfdesktop4, xfce4-panel,
#                        xfce4-settings, dbus-x11 (the session bus the desktop starts on)
#   Used by the engine   xdotool (mouse and keyboard), scrot (screenshots), x11-utils (xdpyinfo), xclip (clipboard),
#                        xfce4-terminal, setsid and pgrep (from util-linux and procps)
#   Browser              Firefox ESR
#   Command line         bash, curl, wget, git, gh (GitHub CLI), jq, less, file, findutils, procps, iproute2,
#                        openssh-client, zip, unzip, xz-utils, ca-certificates
#   Build                build-essential (gcc, g++, make), pkg-config, libssl-dev
#   Python               python3 with pip, venv and headers (python3-dev), pipx
#   .NET                 .NET SDK 10 (LTS) and .NET SDK 11, in /usr/share/dotnet
#   Node.js              Node.js LTS with npm, and corepack enabled for pnpm and yarn
#   Rust                 rustup with a pinned stable toolchain (minimal profile plus rustfmt and clippy), in /opt/rustup
# Left out on purpose: an office suite, a text editor, a file manager, a display manager, a screen locker, a power
# manager, anything that asks for a password or listens on a port, and a screen stream (x11vnc, websockify) until
# the stream route exists. The container is never loosened for a program: what cannot run under a read-only root,
# no capabilities and no-new-privileges is not installed.
#
# The toolchain block (from SHELL to the profile script) is the same as in sandbox-images/base/Dockerfile, so the two
# images can share the build cache for those layers. Change both together. Where per-user state goes at run time is
# described there.
#
# A sandbox runs as `user` with a read-only root, so the session writes only to the home folder (a volume), /tmp
# and /run. The base is pinned by digest, the same one as sandbox-images/base.

FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# https://dotnet.microsoft.com/download, from the release metadata at
# https://builds.dotnet.microsoft.com/dotnet/release-metadata/<major>/releases.json
ARG DOTNET_10_SDK_VERSION=10.0.405
ARG DOTNET_10_SDK_SHA512_AMD64=04194d97c08e371b9a91fa0617ad23dc6b228d3f7c776201c01af1433d569f95f3f30c88c6617c3bbc70f54eb8b4c4333a8b02bdb3ec80fb684dce54e2a37da5
ARG DOTNET_10_SDK_SHA512_ARM64=edd11c67120c01ca567547f5eaf018fbff6dad7f3bf09b2528b81f4e52c99aec931be3a486552578b988937ef3fabf7a097e9d9fdc91473c79503ae3cee8d7bb
ARG DOTNET_11_SDK_VERSION=11.0.101
ARG DOTNET_11_SDK_SHA512_AMD64=295c0ef8402bc44557afca3ec502aae5cff0fd3b0311e3aa617b15b04d5346bec039012c109fc27f116ab4db2b96f3af0846d72b38dfc5fd7d1aa2c0fc2d6c06
ARG DOTNET_11_SDK_SHA512_ARM64=cb8d2352cd729ecfdbf77df0f4fcd35304913bf4a6ad446c07a83b88190a51ec95a643372deca51e5d5ae24a7e539f347daefb7f8b3a20daf7c84d7d6847de7e
# https://nodejs.org/dist/v<version>/SHASUMS256.txt
ARG NODE_VERSION=26.15.0
ARG NODE_SHA256_AMD64=8cca2e7a67e8e7d21ba7929638b18c5ad1c77a3229c1105b687dd1522b7c3fc6
ARG NODE_SHA256_ARM64=9e5b85bcf94d014fa1790a3215f9d72974ad5832fa9f9b9459fa01d415fd30af
# Node.js stopped shipping corepack in version 25. https://registry.npmjs.org/corepack (dist.integrity, as hex)
ARG COREPACK_VERSION=0.37.0
ARG COREPACK_SHA512=514c0655b4f1ef3deda2b51d2625ee957ca16d4e53d4a0a95da984e6897408ea0ed7bf9bae97f6ea3cb97a166f1b42e8e2d8f6291235fdcee8424858196ad38b
# https://static.rust-lang.org/rustup/archive/<version>/<target>/rustup-init.sha256. rustup checks every toolchain
# component it downloads against the release manifest.
ARG RUSTUP_VERSION=1.29.3
ARG RUSTUP_INIT_SHA256_AMD64=b1c8cb14e30889e7e2999e6b69e62d9e9b9ffc0f4df8180564d306d9680e6c55
ARG RUSTUP_INIT_SHA256_ARM64=9f608c142e0e38a78957d0661ba1dfaf0b6fb37184cfaa4b9a0aa57af6184282
ARG RUST_VERSION=1.100.1
# https://github.com/cli/cli/releases/download/v<version>/gh_<version>_checksums.txt
ARG GH_VERSION=2.106.1
ARG GH_SHA256_AMD64=1bbab1a7006c882dcfb729ea48dd592958b0a681b38da26692018f941955266d
ARG GH_SHA256_ARM64=b661012cb007e5bb27ddc95946c1a4280d266f93af0c99cae7623b7480b72024

# Packages come from the digest-pinned base's own release, so a version pin for each would only age.
# libgssapi-krb5-2, libicu72 and libssl3 are what the .NET SDK needs on Debian 12.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        build-essential \
        ca-certificates \
        curl \
        file \
        findutils \
        git \
        jq \
        less \
        libgssapi-krb5-2 \
        libicu72 \
        libssl-dev \
        libssl3 \
        openssh-client \
        pipx \
        pkg-config \
        procps \
        python3 \
        python3-dev \
        python3-pip \
        python3-venv \
        unzip \
        wget \
        xz-utils \
        zip \
    && rm -rf /var/lib/apt/lists/*

# Both SDKs share one folder, as the official installer lays them out. The newer one is unpacked last, so its
# `dotnet` host is the one on the path.
RUN case "$(dpkg --print-architecture)" in \
        amd64) rid=x64; sum10="$DOTNET_10_SDK_SHA512_AMD64"; sum11="$DOTNET_11_SDK_SHA512_AMD64" ;; \
        arm64) rid=arm64; sum10="$DOTNET_10_SDK_SHA512_ARM64"; sum11="$DOTNET_11_SDK_SHA512_ARM64" ;; \
        *) echo "No .NET SDK is pinned for this architecture." >&2; exit 1 ;; \
    esac \
    && mkdir -p /usr/share/dotnet \
    && for pair in "$DOTNET_10_SDK_VERSION $sum10" "$DOTNET_11_SDK_VERSION $sum11"; do \
        version="${pair%% *}"; sum="${pair#* }"; \
        curl -fsSLo /tmp/dotnet.tar.gz \
            "https://builds.dotnet.microsoft.com/dotnet/Sdk/$version/dotnet-sdk-$version-linux-$rid.tar.gz" \
        && echo "$sum  /tmp/dotnet.tar.gz" | sha512sum -c - \
        && tar -xzf /tmp/dotnet.tar.gz -C /usr/share/dotnet --no-same-owner \
        && rm /tmp/dotnet.tar.gz \
        || exit 1; \
    done \
    && ln -s /usr/share/dotnet/dotnet /usr/bin/dotnet

RUN case "$(dpkg --print-architecture)" in \
        amd64) arch=x64; sum="$NODE_SHA256_AMD64" ;; \
        arm64) arch=arm64; sum="$NODE_SHA256_ARM64" ;; \
        *) echo "No Node.js build is pinned for this architecture." >&2; exit 1 ;; \
    esac \
    && curl -fsSLo /tmp/node.tar.xz "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-$arch.tar.xz" \
    && echo "$sum  /tmp/node.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 --no-same-owner \
        --exclude="node-v$NODE_VERSION-linux-$arch/CHANGELOG.md" --exclude="node-v$NODE_VERSION-linux-$arch/README.md" \
    && mkdir -p /usr/local/share/doc/node \
    && mv /usr/local/LICENSE /usr/local/share/doc/node/LICENSE \
    && rm /tmp/node.tar.xz \
    && curl -fsSLo /tmp/corepack.tgz "https://registry.npmjs.org/corepack/-/corepack-$COREPACK_VERSION.tgz" \
    && echo "$COREPACK_SHA512  /tmp/corepack.tgz" | sha512sum -c - \
    && npm install --global --prefix /usr/local --no-audit --no-fund /tmp/corepack.tgz \
    && corepack enable --install-directory /usr/local/bin \
    && rm -rf /tmp/corepack.tgz /root/.npm

RUN case "$(dpkg --print-architecture)" in \
        amd64) target=x86_64-unknown-linux-gnu; sum="$RUSTUP_INIT_SHA256_AMD64" ;; \
        arm64) target=aarch64-unknown-linux-gnu; sum="$RUSTUP_INIT_SHA256_ARM64" ;; \
        *) echo "No rustup build is pinned for this architecture." >&2; exit 1 ;; \
    esac \
    && curl -fsSLo /tmp/rustup-init "https://static.rust-lang.org/rustup/archive/$RUSTUP_VERSION/$target/rustup-init" \
    && echo "$sum  /tmp/rustup-init" | sha256sum -c - \
    && chmod 0755 /tmp/rustup-init \
    && RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo /tmp/rustup-init -y --no-modify-path --profile minimal \
        --default-toolchain "$RUST_VERSION" --component rustfmt,clippy \
    && rm -rf /tmp/rustup-init /opt/rustup/downloads /opt/rustup/tmp /opt/cargo/registry \
    && chmod -R a+rX /opt/rustup /opt/cargo

RUN case "$(dpkg --print-architecture)" in \
        amd64) arch=amd64; sum="$GH_SHA256_AMD64" ;; \
        arm64) arch=arm64; sum="$GH_SHA256_ARM64" ;; \
        *) echo "No GitHub CLI build is pinned for this architecture." >&2; exit 1 ;; \
    esac \
    && curl -fsSLo /tmp/gh.tar.gz "https://github.com/cli/cli/releases/download/v$GH_VERSION/gh_${GH_VERSION}_linux_$arch.tar.gz" \
    && echo "$sum  /tmp/gh.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/gh.tar.gz -C /tmp --no-same-owner \
    && install -m 0755 "/tmp/gh_${GH_VERSION}_linux_$arch/bin/gh" /usr/local/bin/gh \
    && rm -rf /tmp/gh.tar.gz "/tmp/gh_${GH_VERSION}_linux_$arch"

# The root is read-only at run time, so per-user state goes to the home folder. Every tool is pointed at the
# system's CA bundle, so a certificate the operator adds to the image is trusted everywhere at once.
# PIP_BREAK_SYSTEM_PACKAGES lets `pip install --user` write to ~/.local past Debian's externally-managed marker. The
# system's own packages stay read-only either way, so it can only change the user's folder.
ENV DOTNET_ROOT=/usr/share/dotnet \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_GENERATE_ASPNET_CERTIFICATE=false \
    DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    NPM_CONFIG_PREFIX=/home/user/.npm-global \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/home/user/.cargo \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_DIR=/etc/ssl/certs \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt \
    PATH=/home/user/.local/bin:/home/user/.cargo/bin:/home/user/.npm-global/bin:/home/user/.dotnet/tools:/opt/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# A login shell resets PATH in /etc/profile. This puts the toolchains back on it.
RUN printf 'export PATH="%s"\n' "$PATH" > /etc/profile.d/toolchains.sh

# Packages come from the digest-pinned base's own release, so a version pin for each would only age.
# --no-install-recommends keeps out the power manager, screen locker and file manager Xfce would otherwise suggest.
# Kept apart from the profile script so the shared toolchain layers end at the same step in both images.
# hadolint ignore=DL3008,DL3059
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        adwaita-icon-theme \
        dbus-x11 \
        firefox-esr \
        fonts-dejavu-core \
        fonts-liberation \
        iproute2 \
        scrot \
        util-linux \
        x11-utils \
        xclip \
        xdotool \
        xfce4-panel \
        xfce4-session \
        xfce4-settings \
        xfce4-terminal \
        xfdesktop4 \
        xfwm4 \
        xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /home/user --shell /bin/bash --uid 1000 user \
    && install -d -o 1000 -g 1000 -m 0700 /home/user/data \
    && ln -s /home/user/data /data

# Firefox reads the proxy address from the environment but not the login inside it, so one started from a bot's
# command, rather than from the desktop, stops at a proxy sign-in box. The desktop runs a relay on 127.0.0.1:3128
# that adds the login (DesktopCommands.ProxyLoginRelay). This wrapper points Firefox only at that loopback relay; if
# the relay is unavailable, Firefox fails locally instead of asking the person for Drover's proxy login. The 3128 here
# must match DesktopCommands.RelayPort.
RUN printf '%s\n' \
        '#!/bin/bash' \
        'case "${HTTPS_PROXY:-}" in' \
        '  http://*:*@*)' \
        '    relay=http://127.0.0.1:3128' \
        '    export HTTPS_PROXY=$relay HTTP_PROXY=$relay https_proxy=$relay http_proxy=$relay' \
        '    ;;' \
        'esac' \
        'exec /usr/bin/firefox-esr "$@"' \
        > /usr/local/bin/firefox-esr \
    && chmod 0755 /usr/local/bin/firefox-esr \
    && ln -s /usr/local/bin/firefox-esr /usr/local/bin/firefox

# No accessibility bridge: nothing in the sandbox reads it, and it starts a bus service that has nothing to serve.
ENV NO_AT_BRIDGE=1

USER 1000:1000
WORKDIR /home/user

CMD ["sleep", "infinity"]
