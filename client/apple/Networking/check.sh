#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/../../.." && pwd)
here=$(cd "$(dirname "$0")" && pwd)
out=${TMPDIR:-/tmp}/drover-apple-http-check
rm -rf "$out"
mkdir -p "$out/inc/React" "$out/inc/RCTDeprecation"

python3 - "$root" "$out" <<'PY'
import os, sys
root, out = sys.argv[1], sys.argv[2]
inc = os.path.join(out, "inc/React")
react = os.path.join(root, "client/node_modules/react-native/React")
if not os.path.isdir(react):
    raise SystemExit("Install client npm packages before compiling the Apple HTTP module.")
for dirpath, _, files in os.walk(react):
    for name in files:
        if name.endswith(".h"):
            dst = os.path.join(inc, name)
            if not os.path.exists(dst):
                os.symlink(os.path.join(dirpath, name), dst)
dep = os.path.join(root, "client/node_modules/react-native/ReactApple/Libraries/RCTFoundation/RCTDeprecation/Exported/RCTDeprecation.h")
os.symlink(dep, os.path.join(out, "inc/RCTDeprecation/RCTDeprecation.h"))
PY

xcrun clang++ -std=c++20 -fobjc-arc -fmodules -framework Foundation \
  "$here/DroverHttp.mm" "$here/tests/DroverHttpCheck.mm" \
  -I "$here" -o "$out/DroverHttpCheck"
"$out/DroverHttpCheck"

xcrun clang++ -std=c++20 -fobjc-arc -fmodules -framework Foundation \
  "$here/DroverHttp.mm" "$here/tests/DroverHttpOnce.mm" \
  -I "$here" -o "$out/DroverHttpOnce"
(cd "$root/client" && node "$here/tests/appleAttachmentLoopback.mjs" "$out/DroverHttpOnce")

xcrun clang++ -std=c++20 -fobjc-arc -fmodules -framework Foundation \
  "$here/DroverSocket.mm" "$here/tests/DroverSocketCheck.mm" \
  -I "$here" -o "$out/DroverSocketCheck"
"$out/DroverSocketCheck"
(cd "$root/client" && node "$here/tests/run-socket-check.mjs" "$out/DroverSocketCheck")

xcrun clang++ -std=c++20 -fobjc-arc -fmodules -framework Foundation \
  "$here/DroverSocket.mm" "$here/tests/DroverSocketOnce.mm" \
  -I "$here" -o "$out/DroverSocketOnce"
(cd "$root/client" && node "$here/tests/appleSocketLoopback.mjs" "$out/DroverSocketOnce")

compile() {
  local sdk=$1 target=$2
  shift 2
  local sysroot
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -fmodules -c "$here/DroverHttp.mm" -I "$here" -o "$out/DroverHttp-$target.o"
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -fmodules -c "$here/DroverHttpModule.mm" -I "$here" -I "$out/inc" -o "$out/DroverHttpModule-$target.o"
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -fmodules -c "$here/DroverSocket.mm" -I "$here" -o "$out/DroverSocket-$target.o"
  xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sysroot" "$@" \
    -std=c++20 -fobjc-arc -fmodules -c "$here/DroverSocketModule.mm" -I "$here" -I "$out/inc" -o "$out/DroverSocketModule-$target.o"
}

compile iphoneos arm64-apple-ios17.0
compile iphonesimulator arm64-apple-ios17.0-simulator
macos=$(xcrun --sdk macosx --show-sdk-path)
compile macosx arm64-apple-ios17.0-macabi \
  -iframework "$macos/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$macos/System/iOSSupport/usr/include"

echo "Apple HTTP and call socket compiled for iOS, iOS simulator, and Mac Catalyst"
