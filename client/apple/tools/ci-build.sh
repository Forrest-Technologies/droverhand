#!/bin/bash
# Build and check one unsigned Apple candidate on a hosted runner. Reads no secret and uploads nothing.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
tools="$apple_root/tools"

case "${1:-}:$#" in
  ios:3 | mac:2) ;;
  *)
    echo "Usage: ci-build.sh ios <marketing-version> <build-number> | ci-build.sh mac <version>" >&2
    exit 1
    ;;
esac
export DROVER_APPLE_SDK="$apple_root/.sdk"

npm ci --prefix "$apple_root/.." --ignore-scripts --no-audit --no-fund
python3 "$tools/provision_sdk.py" fetch "$DROVER_APPLE_SDK"
python3 "$tools/apple_preview.py" toolchain
if [[ $1 == ios ]]; then
  "$tools/package-testflight.sh" "$2" "$3"
  frameworks="$apple_root/build/testflight/DroverHand.app/Frameworks"
else
  "$tools/package-catalyst.sh" "$apple_root/build/catalyst-release" "$2"
  frameworks="$apple_root/build/catalyst-release/DroverHand.app/Contents/Frameworks"
fi
python3 "$tools/apple_preview.py" slices "$1" "$frameworks"
