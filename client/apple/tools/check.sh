#!/bin/bash
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
(cd "$client_root" && npm run typecheck && npm test && npm run bundle:apple)
"$apple_root/tools/check-keychain.sh"
"$apple_root/tools/check-paste-image.sh"
"$apple_root/tools/check-upgrade-session.sh"
"$apple_root/Push/check.sh"
"$apple_root/RunStatus/check.sh"
"$apple_root/tools/bundle.sh"
for rid in iossimulator-arm64 ios-arm64 maccatalyst-arm64; do
  "$apple_root/tools/build.sh" "$rid"
done
