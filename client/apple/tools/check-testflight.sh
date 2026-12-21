#!/bin/bash
# Package the unsigned production-identity staging app and prove distribution stays closed.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
version=${1:-0.1.0}
build=${2:-1}

python3 "$apple_root/tools/test-packaging.py"
python3 "$apple_root/tools/test-run-widget.py"
python3 "$apple_root/tools/test-notices.py"
"$apple_root/tools/check-upgrade-session.sh"
python3 "$apple_root/tools/test-testflight-signing.py"
"$apple_root/tools/package-testflight.sh" "$version" "$build"
python3 "$apple_root/tools/verify-testflight.py" \
  "$apple_root/build/testflight/DroverHand.app" \
  --version "$version" --build "$build" --require-unsigned

set +e
python3 "$apple_root/tools/preflight-distribution.py" \
  --app "$apple_root/build/testflight/DroverHand.app" \
  --version "$version" --build "$build" \
  --require-unsigned
status=$?
set -e
if [[ $status -eq 0 ]]; then
  echo "Distribution preflight must fail closed while reviews and signing gates remain." >&2
  exit 1
fi
echo "Distribution preflight failed closed as required."
