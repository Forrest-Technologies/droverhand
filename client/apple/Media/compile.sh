#!/bin/bash
# Offline compile and native checks for the Apple call media ports.
# Does not open a microphone, start a simulator, or sign an app.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
out=${DROVER_APPLE_MEDIA_OUT:-"$root/../build/media"}
mkdir -p "$out"

core=(
  "$root/DroverPlayback.mm"
  "$root/DroverCapture.mm"
  "$root/DroverAvatar.mm"
  "$root/DroverSpeechDecode.mm"
)
graph=(
  "$root/DroverAudioGraph.mm"
)
rn=(
  "$root/DroverMediaModule.mm"
  "$root/DroverAvatarView.mm"
)

compile_macos_tests() {
  local sdk
  sdk=$(xcrun --sdk macosx --show-sdk-path)
  xcrun --sdk macosx clang++ -target arm64-apple-macos14.0 -isysroot "$sdk" -std=c++20 -fobjc-arc -O0 -g \
    -Wall -Wextra -Wno-unused-parameter \
    -framework Foundation -framework AVFoundation -framework AVFAudio -framework AudioToolbox \
    -framework ImageIO -framework CoreGraphics -framework CoreServices \
    "${core[@]}" "$root/tests/MediaCoreTests.mm" -o "$out/MediaCoreTests"
  "$out/MediaCoreTests"
}

compile_target() {
  local name=$1 sdk=$2 target=$3
  shift 3
  local dir="$out/$name"
  mkdir -p "$dir"
  local file
  for file in "${core[@]}" "${graph[@]}"; do
    xcrun --sdk "$sdk" clang++ "$@" -target "$target" -isysroot "$(xcrun --sdk "$sdk" --show-sdk-path)" \
      -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Wno-unused-parameter \
      -c "$file" -o "$dir/$(basename "$file" .mm).o"
  done
}

compile_rn() {
  local name=$1 sdk=$2 abi=$3 target=$4
  shift 4
  local headers=${DROVER_RN_SDK:-}
  if [[ -z "$headers" ]]; then
    echo "Skipping React Native module compile for $name; set DROVER_RN_SDK to a React Native Apple SDK root."
    return 0
  fi
  local dir="$out/$name"
  mkdir -p "$dir"
  local sysroot
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  local file
  for file in "${rn[@]}"; do
    xcrun --sdk "$sdk" clang++ "$@" -target "$target" -isysroot "$sysroot" \
      -isystem "$headers/core/ReactNativeHeaders.xcframework/$abi/Headers" \
      -isystem "$headers/dependencies/packages/react-native/third-party/ReactNativeDependenciesHeaders.xcframework/$abi/Headers" \
      -F "$headers/core/React.xcframework/$abi" \
      -iframework "$headers/core/React.xcframework/$abi" \
      -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Wno-unused-parameter \
      -c "$file" -o "$dir/$(basename "$file" .mm).o"
  done
}

compile_macos_tests

ios_sim_sdk=$(xcrun --sdk iphonesimulator --show-sdk-path)
compile_target ios-simulator iphonesimulator arm64-apple-ios17.0-simulator
compile_target ios-device iphoneos arm64-apple-ios17.0
mac_sdk=$(xcrun --sdk macosx --show-sdk-path)
compile_target mac-catalyst macosx arm64-apple-ios17.0-macabi \
  -iframework "$mac_sdk/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$mac_sdk/System/iOSSupport/usr/include"

compile_rn ios-simulator iphonesimulator ios-arm64_x86_64-simulator arm64-apple-ios17.0-simulator
compile_rn ios-device iphoneos ios-arm64 arm64-apple-ios17.0
compile_rn mac-catalyst macosx ios-arm64_x86_64-maccatalyst arm64-apple-ios17.0-macabi \
  -iframework "$mac_sdk/System/iOSSupport/System/Library/Frameworks" \
  -isystem "$mac_sdk/System/iOSSupport/usr/include"

echo "Apple media compile finished in $out"
