#!/bin/bash
# Offline store checks and compilation for the Apple sharing host and extension.
# Does not launch a simulator, sign, or talk to Apple.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
apple_root=$(cd "$here/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
out=${TMPDIR:-/tmp}/drover-apple-share-check
rm -rf "$out"
mkdir -p "$out/inc/React" "$out/inc/RCTDeprecation"

python3 - "$client_root" "$out" <<'PY'
import os, sys
root, out = sys.argv[1], sys.argv[2]
inc = os.path.join(out, "inc/React")
react = os.path.join(root, "node_modules/react-native/React")
if not os.path.isdir(react):
    raise SystemExit("Install client npm packages before compiling the Apple sharing module.")
for dirpath, _, files in os.walk(react):
    for name in files:
        if name.endswith(".h"):
            dst = os.path.join(inc, name)
            if not os.path.exists(dst):
                os.symlink(os.path.join(dirpath, name), dst)
dep = os.path.join(root, "node_modules/react-native/ReactApple/Libraries/RCTFoundation/RCTDeprecation/Exported/RCTDeprecation.h")
os.symlink(dep, os.path.join(out, "inc/RCTDeprecation/RCTDeprecation.h"))
PY

xcrun clang++ -std=c++20 -fobjc-arc -fmodules -framework Foundation \
  "$here/DroverShareStore.mm" "$here/tests/DroverShareStoreCheck.mm" \
  -I "$here" -o "$out/DroverShareStoreCheck"
"$out/DroverShareStoreCheck"

compile() {
  local sdk=$1 target=$2
  shift 2
  local sysroot extra=("$@")
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" ${extra[@]+"${extra[@]}"} \
    -std=c++20 -fobjc-arc -fmodules -Werror -Wall -Wextra -c "$here/DroverShareStore.mm" \
    -I "$here" -o "$out/DroverShareStore-$target.o"
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" ${extra[@]+"${extra[@]}"} \
    -std=c++20 -fobjc-arc -fmodules -Werror -Wall -Wextra -c "$here/DroverSharing.mm" \
    -I "$here" -I "$out/inc" -o "$out/DroverSharing-$target.o"
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" ${extra[@]+"${extra[@]}"} \
    -std=c++20 -fobjc-arc -fmodules -Werror -Wall -Wextra -fapplication-extension \
    -c "$apple_root/ShareExtension/ShareViewController.mm" \
    -I "$here" -o "$out/ShareViewController-$target.o"
}

compile iphoneos arm64-apple-ios17.0
compile iphonesimulator arm64-apple-ios17.0-simulator
macos=$(xcrun --sdk macosx --show-sdk-path)
compile macosx arm64-apple-ios17.0-macabi \
  -iframework "$macos/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$macos/System/iOSSupport/usr/include"

echo "Apple sharing compiled for iOS, iOS simulator, and Mac Catalyst"
