#!/bin/bash
# Opt-in unsigned share-extension packaging. Does not sign, entitle, or change
# default Apple builds. Wave 52 owns common packaging; this helper only copies
# a compiled extension into an already built app.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
apple_root=$(cd "$here/.." && pwd)

app=${1:-}
rid=${2:-}
if [[ -z $app || -z $rid || ! -d $app ]]; then
  echo "Usage: package.sh <app> <iossimulator-arm64|ios-arm64|maccatalyst-arm64>" >&2
  exit 1
fi

case $rid in
  iossimulator-arm64) sdkname=iphonesimulator; target=arm64-apple-ios17.0-simulator; platform=iPhoneSimulator;;
  ios-arm64) sdkname=iphoneos; target=arm64-apple-ios17.0; platform=iPhoneOS;;
  maccatalyst-arm64) sdkname=macosx; target=arm64-apple-ios17.0-macabi; platform=MacOSX;;
  *) echo "Choose iossimulator-arm64, ios-arm64, or maccatalyst-arm64" >&2; exit 1;;
esac

sysroot=$(xcrun --sdk "$sdkname" --show-sdk-path)
catalyst=()
if [[ $rid == maccatalyst-arm64 ]]; then
  catalyst=(
    -iframework "$sysroot/System/iOSSupport/System/Library/Frameworks"
    -isystem "$sysroot/System/iOSSupport/usr/include"
  )
fi

if [[ -d "$app/Contents" ]]; then
  plugins="$app/Contents/PlugIns"
  info="$app/Contents/Info.plist"
else
  plugins="$app/PlugIns"
  info="$app/Info.plist"
fi
extension="$plugins/Share.appex"
rm -rf "$extension"
mkdir -p "$extension"

python3 - "$apple_root" "$info" "$extension" "$platform" <<'PY'
from pathlib import Path
import plistlib
import sys

root, info_path, extension, platform = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
host = plistlib.loads(info_path.read_bytes())
source = plistlib.loads((root / "ShareExtension" / "Info.plist").read_bytes())
identity = host["CFBundleIdentifier"]
if identity not in ("ai.droverhand.client.dev", "ai.droverhand.client"):
    raise SystemExit(f"Unexpected host identifier {identity}")
for key in ("CFBundleVersion", "CFBundleShortVersionString", "MinimumOSVersion", "CFBundleDevelopmentRegion"):
    if key in host:
        source[key] = host[key]
source["CFBundleIdentifier"] = identity + ".Share"
source["CFBundleDisplayName"] = host.get("CFBundleDisplayName") or host.get("CFBundleName") or "DroverHand"
source["CFBundleSupportedPlatforms"] = [platform]
extension.joinpath("Info.plist").write_bytes(plistlib.dumps(source))
PY

xcrun --sdk "$sdkname" clang++ \
  -target "$target" -isysroot "$sysroot" ${catalyst[@]+"${catalyst[@]}"} \
  -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
  -fapplication-extension \
  -I "$here" \
  "$here/DroverShareStore.mm" "$apple_root/ShareExtension/ShareViewController.mm" \
  -framework Foundation -framework UIKit -framework UniformTypeIdentifiers \
  -e _NSExtensionMain \
  -o "$extension/DroverShare"

python3 "$here/verify.py" "$app" --require-extension --require-unsigned
echo "Packaged unsigned share extension into $app"
