#!/bin/bash
# Reproduce the Apple Hermes ZIP/miniz and SocketRocket notice inspection.
# Does not rebuild Hermes, change notices, or grant a license approval.
set -euo pipefail
audit_root=$(cd "$(dirname "$0")" && pwd)
sdk=${DROVER_APPLE_SDK:-}
app=${DROVER_APPLE_STAGED_APP:-}
rebuild=${DROVER_APPLE_REBUILD_ROOT:-}
if [[ -z $sdk ]]; then
  echo "Set DROVER_APPLE_SDK to the pinned React Native and Hermes Apple frameworks." >&2
  exit 1
fi
args=(--sdk "$sdk")
if [[ -n $app ]]; then
  args+=(--app "$app")
fi
if [[ -n $rebuild ]]; then
  args+=(--rebuild-root "$rebuild")
fi
python3 "$audit_root/check.py" "${args[@]}"
