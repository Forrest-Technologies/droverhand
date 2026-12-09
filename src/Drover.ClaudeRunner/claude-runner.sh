#!/bin/bash
# Starts the Claude runner (docs/adr/0040). The first start installs the provider's command line tool with the
# provider's own installer into the volume at $HOME, unchanged. Later starts find it there and install nothing.
set -euo pipefail

cli="$HOME/.local/bin/claude"

if [ ! -x "$cli" ]; then
    echo "Installing the Claude Code command line tool (${CLAUDE_CODE_VERSION}) from the provider's installer."
    curl -fsSL https://claude.ai/install.sh | bash -s "$CLAUDE_CODE_VERSION"
fi

exec dotnet /app/Drover.ClaudeRunner.dll
