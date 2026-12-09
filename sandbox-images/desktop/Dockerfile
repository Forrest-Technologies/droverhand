# The desktop image for sandboxes with a screen (docs/architecture/07-sandbox.md, "Computer use"). It is the base image
# (sandbox-images/base) plus a display server, a minimal desktop session and the programs the computer tools call.
# The operator builds it on their own machine: `docker compose build sandbox-desktop-image` for Docker sandboxes, or as
# a template in their own E2B account (sandbox-images/README.md). Nothing is pulled from a registry at run time, and
# every package comes from the pinned base's own Debian release.
#
# Notable programs installed:
#   Display and session  Xvfb (the display server), xfce4-session, xfwm4 (window manager), xfdesktop4, xfce4-panel,
#                        xfce4-settings, dbus-x11 (the session bus the desktop starts on)
#   Used by the engine   xdotool (mouse and keyboard), scrot (screenshots), x11-utils (xdpyinfo), xclip (clipboard),
#                        xfce4-terminal, setsid and pgrep (from util-linux and procps)
#   Browser              Firefox ESR
#   Command line         bash, curl, git, python3 (with venv), findutils, iproute2, ca-certificates
# Left out on purpose: an office suite, a text editor, a file manager, a display manager, a screen locker, a power
# manager, anything that asks for a password or listens on a port, and a screen stream (x11vnc, websockify) until
# the stream route exists. The container is never loosened for a program: what cannot run under a read-only root,
# no capabilities and no-new-privileges is not installed.
#
# A sandbox runs as `user` with a read-only root, so the session writes only to the home folder (a volume), /tmp
# and /run. The base is pinned by digest, the same one as sandbox-images/base.

FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e

# Packages come from the digest-pinned base's own release, so a version pin for each would only age.
# --no-install-recommends keeps out the power manager, screen locker and file manager Xfce would otherwise suggest.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        adwaita-icon-theme \
        bash \
        ca-certificates \
        curl \
        dbus-x11 \
        findutils \
        firefox-esr \
        fonts-dejavu-core \
        fonts-liberation \
        git \
        iproute2 \
        procps \
        python3 \
        python3-venv \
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
    && useradd --create-home --home-dir /home/user --shell /bin/bash --uid 1000 user

# No accessibility bridge: nothing in the sandbox reads it, and it starts a bus service that has nothing to serve.
ENV NO_AT_BRIDGE=1

USER 1000:1000
WORKDIR /home/user

CMD ["sleep", "infinity"]
