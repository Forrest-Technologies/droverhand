#!/bin/bash
# Compile and exercise the production Apple upgrade-session helper with fake
# stores. Does not launch a simulator or a device, and does not print secrets.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
out=${TMPDIR:-/tmp}/drover-apple-upgrade-session-check
rm -rf "$out"
mkdir -p "$out"

macos=$(xcrun --sdk macosx --show-sdk-path)
xcrun --sdk macosx clang++ -target arm64-apple-macos14.0 -isysroot "$macos" \
  -std=c++20 -fobjc-arc -O0 -g -Wall -Wextra -Werror \
  -I "$apple_root" \
  -framework Foundation -framework Security \
  "$apple_root/Keychain.mm" "$apple_root/UpgradeSession.mm" "$apple_root/tests/UpgradeSessionCheck.mm" \
  -o "$out/UpgradeSessionCheck"
"$out/UpgradeSessionCheck"

compile() {
  local sdk=$1 target=$2
  shift 2
  local sysroot
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
    -I "$apple_root" \
    -c "$apple_root/UpgradeSession.mm" -o "$out/UpgradeSession-$target.o"
}

compile iphoneos arm64-apple-ios17.0
compile iphonesimulator arm64-apple-ios17.0-simulator
compile macosx arm64-apple-ios17.0-macabi \
  -iframework "$macos/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$macos/System/iOSSupport/usr/include"

echo "Upgrade session helper compiled for iOS, iOS simulator, and Mac Catalyst"
