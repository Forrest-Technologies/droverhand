#!/bin/bash
# Installs the Claude Code command line tool with the provider's own installer, unchanged, into $HOME/.local/bin
# (docs/adr/0040). The Claude runner runs this as its own user at the first sign-in that finds no working tool, never
# when it starts. The installer is saved to a file and then run, so a download cut short runs nothing.
# CLAUDE_CODE_VERSION picks the release: the version below by default, which DroverHand was tested with, or the
# operator's own choice (a version number, stable or latest).
set -euo pipefail

version="${CLAUDE_CODE_VERSION:-2.1.332}"
installer="$(mktemp "${TMPDIR:-/tmp}/claude-installer.XXXXXX")"
trap 'rm -f "$installer"' EXIT

curl -fsSL --proto '=https' --tlsv1.2 -o "$installer" https://claude.ai/install.sh
bash "$installer" "$version"
