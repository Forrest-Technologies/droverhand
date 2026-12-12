#!/usr/bin/env bash
# Hosted runners can have no Ubuntu sources or an unrelated feed that rejects updates.
# Scope both commands to the signed Ubuntu archives for this runner's release.
set -euo pipefail

# shellcheck source=/dev/null
. /etc/os-release
sources=$(mktemp --suffix=.sources)
trap 'rm -f "$sources"' EXIT
cat > "$sources" <<SOURCES
Types: deb
URIs: https://archive.ubuntu.com/ubuntu
Suites: ${VERSION_CODENAME:?} ${VERSION_CODENAME}-updates ${VERSION_CODENAME}-security
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
SOURCES
chmod 644 "$sources"

apt=(sudo apt-get -o "Dir::Etc::sourcelist=$sources" -o Dir::Etc::sourceparts=- -o Acquire::Retries=3)
"${apt[@]}" update --no-list-cleanup --error-on=any
"${apt[@]}" install --yes "$@"
