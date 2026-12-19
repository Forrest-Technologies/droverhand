#!/bin/bash
# Offline Catalyst packaging tests. Builds at most one unsigned candidate when the pinned SDK is already present.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
version=${1:-0.1.0}

python3 "$apple_root/tools/test-catalyst-signing.py"
python3 "$apple_root/tools/test-catalyst.py"
python3 "$apple_root/tools/test-notices.py"

sdk=${DROVER_APPLE_SDK:-}
if [[ -z $sdk && -d "$apple_root/.sdk/core" ]]; then
  sdk="$apple_root/.sdk"
fi
if [[ -z $sdk ]]; then
  echo "Pinned Apple SDK is not present. Offline Catalyst tests passed; skipped the unsigned build."
  exit 0
fi
if [[ ! -d "$client_root/node_modules" ]]; then
  echo "Client npm packages are not present. Offline Catalyst tests passed; skipped the unsigned build."
  exit 0
fi

out="$apple_root/build/catalyst-candidate"
rm -rf "$out"
"$apple_root/tools/package-catalyst.sh" "$out" "$version"
python3 "$apple_root/tools/verify-catalyst.py" \
  "$out/DroverHand.app" --version "$version" --require-unsigned \
  --entitlements "$out/Catalyst.entitlements"

set +e
python3 "$apple_root/tools/preflight-catalyst.py" \
  --app "$out/DroverHand.app" \
  --version "$version" \
  --require-unsigned \
  --entitlements "$out/Catalyst.entitlements"
status=$?
set -e
if [[ $status -eq 0 ]]; then
  echo "Distribution preflight must fail closed while reviews and signing gates remain." >&2
  exit 1
fi
echo "Distribution preflight failed closed as required."
