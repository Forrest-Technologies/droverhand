#!/bin/bash
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
# shellcheck source=sdk.sh
source "$apple_root/tools/sdk.sh"
sdk=$(drover_apple_sdk)
drover_require_sdk "$sdk"
hermesc=$(drover_hermesc "$sdk")
mkdir -p "$apple_root/build"
(cd "$client_root" && node bundle.cjs ios --entry index.apple.js --apple-host --out "$apple_root/build/main.js" \
  --packages-out "$apple_root/build/js-packages.json")
"$hermesc" -O -w -emit-binary -out "$apple_root/build/main.jsbundle" "$apple_root/build/main.js"
