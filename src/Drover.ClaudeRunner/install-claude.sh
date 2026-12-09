#!/bin/bash
# Installs the Claude Code command line tool with the provider's own installer, unchanged, into $HOME/.local/bin
# (docs/adr/0040). The Claude runner runs this at the first sign-in that finds no tool, never when it starts.
set -euo pipefail

curl -fsSL https://claude.ai/install.sh | bash -s "${CLAUDE_CODE_VERSION:-stable}"
