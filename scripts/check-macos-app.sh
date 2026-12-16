#!/usr/bin/env bash
set -euo pipefail

app=${1:?mounted DroverHand.app path is required}
codesign --verify --deep --strict "$app"
macos="$app/Contents/MacOS"
resources="$app/Contents/Resources"
test -s "$macos/Drover.Native.dll"
test -s "$macos/System.Private.CoreLib.dll"
test -s "$resources/libhostfxr.dylib"
test -s "$resources/Resources/Assets/Fonts/Inter.ttf.manifest"
test -s "$resources/Resources/Uno.Fonts.Fluent/Fonts/uno-fluentui-assets.ttf"

# Launch only in the unprivileged build job. A valid signature alone does
# not prove the self-contained host can load its runtime on a clean Mac.
home=$(mktemp -d)
trap 'rm -rf "$home"' EXIT
HOME="$home" CFFIXED_USER_HOME="$home" "$macos/Drover.Native" > "$home/launch.log" 2>&1 &
pid=$!
sleep 8
if ! kill -0 "$pid" 2>/dev/null; then
  echo "::error::DroverHand exited during startup."
  exit 1
fi
kill "$pid"
wait "$pid" || true
