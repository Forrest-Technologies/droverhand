#!/bin/bash
# Compile and, on the Mac host, exercise Keychain storage. Does not launch a
# simulator or a device, and does not print stored values.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
out=${TMPDIR:-/tmp}/drover-apple-keychain-check
rm -rf "$out"
mkdir -p "$out"

macos=$(xcrun --sdk macosx --show-sdk-path)
xcrun --sdk macosx clang++ -target arm64-apple-macos14.0 -isysroot "$macos" \
  -std=c++20 -fobjc-arc -O0 -g -Wall -Wextra -Werror \
  -I "$apple_root" \
  -framework Foundation -framework Security \
  "$apple_root/Keychain.mm" "$apple_root/tests/KeychainCheck.mm" \
  -o "$out/KeychainCheck"
"$out/KeychainCheck"

xcrun --sdk macosx clang++ -target arm64-apple-macos14.0 -isysroot "$macos" \
  -std=c++20 -fobjc-arc -O0 -g -Wall -Wextra -Werror \
  -DDROVER_KEYCHAIN_TESTING=1 \
  -I "$apple_root" \
  -framework Foundation -framework Security \
  "$apple_root/Keychain.mm" "$apple_root/tests/KeychainPolicyCheck.mm" \
  -o "$out/KeychainPolicyCheck"
"$out/KeychainPolicyCheck"

compile() {
  local sdk=$1 target=$2
  shift 2
  local sysroot
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
    -I "$apple_root" \
    -c "$apple_root/Keychain.mm" -o "$out/Keychain-$target.o"
}

compile iphoneos arm64-apple-ios17.0
compile iphonesimulator arm64-apple-ios17.0-simulator
compile macosx arm64-apple-ios17.0-macabi \
  -iframework "$macos/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$macos/System/iOSSupport/usr/include"

# Catalyst uses the data-protection Keychain. A missing-item read is not proof
# that a write can persist, so this host check records the store's real mode.
xcrun --sdk macosx clang++ -target arm64-apple-ios17.0-macabi -isysroot "$macos" \
  -iframework "$macos/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$macos/System/iOSSupport/usr/include" \
  -std=c++20 -fobjc-arc -O0 -g -Wall -Wextra -Werror \
  -I "$apple_root" \
  -framework Foundation -framework Security \
  "$apple_root/Keychain.mm" "$apple_root/tests/KeychainCheck.mm" \
  -o "$out/KeychainCheckCatalyst"
"$out/KeychainCheckCatalyst"

echo "Keychain compiled for iOS, iOS simulator, and Mac Catalyst"
