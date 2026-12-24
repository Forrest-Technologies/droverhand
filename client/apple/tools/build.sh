#!/bin/bash
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
# shellcheck source=sdk.sh
source "$apple_root/tools/sdk.sh"

rid=${1:-}
case $rid in
  iossimulator-arm64) sdkname=iphonesimulator; abi=ios-arm64_x86_64-simulator; hermes_abi=ios-arm64_x86_64-simulator; target=arm64-apple-ios17.0-simulator; platform=iPhoneSimulator;;
  ios-arm64) sdkname=iphoneos; abi=ios-arm64; hermes_abi=ios-arm64; target=arm64-apple-ios17.0; platform=iPhoneOS;;
  maccatalyst-arm64) sdkname=macosx; abi=ios-arm64_x86_64-maccatalyst; hermes_abi=ios-arm64_x86_64-maccatalyst; target=arm64-apple-ios17.0-macabi; platform=MacOSX;;
  *) echo "Choose iossimulator-arm64, ios-arm64, or maccatalyst-arm64" >&2; exit 1;;
esac

sdk=$(drover_apple_sdk)
drover_require_sdk "$sdk"
sysroot=$(xcrun --sdk "$sdkname" --show-sdk-path)
out="$apple_root/build/$rid"
obj="$out/obj"
rm -rf "$out"
mkdir -p "$obj"

if [[ ! -f "$apple_root/build/main.jsbundle" || ! -f "$apple_root/build/js-packages.json" ]]; then
  "$apple_root/tools/bundle.sh"
fi

sources=("$apple_root/main.mm" "$apple_root/Host.mm" "$apple_root/Bridge.mm" "$apple_root/Keychain.mm" "$apple_root/UpgradeSession.mm" "$apple_root/RunStatus/DroverRunStatusNotice.mm")
shopt -s nullglob
# #1851 drops self-registering modules here. #1853 drops Media modules here.
for extra in "$apple_root"/Networking/*.mm "$apple_root"/Media/*.mm "$apple_root"/Files/*.mm "$apple_root"/Push/*.mm "$apple_root"/Sharing/*.mm; do
  sources+=("$extra")
done
shopt -u nullglob
if [[ $rid == maccatalyst-arm64 ]]; then
  sources+=("$apple_root/Desktop/DroverDesktop.mm" "$apple_root/Desktop/DroverDesktopHelper.mm")
fi

hermes_fw="$sdk/hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework"

includes=(
  -isystem "$sdk/core/ReactNativeHeaders.xcframework/$abi/Headers"
  -isystem "$sdk/core/React.xcframework/$abi/React.framework/Headers"
  -isystem "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependenciesHeaders.xcframework/$abi/Headers"
  -F "$sdk/core/React.xcframework/$abi"
  -F "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi"
  -F "$hermes_fw/$hermes_abi"
)
catalyst=()
if [[ $rid == maccatalyst-arm64 ]]; then
  catalyst=(
    -iframework "$sysroot/System/iOSSupport/System/Library/Frameworks"
    -isystem "$sysroot/System/iOSSupport/usr/include"
  )
fi

if [[ $rid == maccatalyst-arm64 ]]; then
  app="$out/DroverHand Dev.app"
  mkdir -p "$app/Contents/MacOS" "$app/Contents/Frameworks" "$app/Contents/Resources"
  binary="$app/Contents/MacOS/DroverHandDev"
  rpath="@executable_path/../Frameworks"
  cp "$apple_root/Info.plist" "$app/Contents/Info.plist"
  /usr/libexec/PlistBuddy -c "Set :LSRequiresIPhoneOS false" "$app/Contents/Info.plist"
  /usr/libexec/PlistBuddy -c "Add :LSMinimumSystemVersion string 14.0" "$app/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Set :LSMinimumSystemVersion 14.0" "$app/Contents/Info.plist"
  printf 'APPL????' > "$app/Contents/PkgInfo"
  ditto "$apple_root/build/main.jsbundle" "$app/Contents/Resources/main.jsbundle"
  ditto "$sdk/core/React.xcframework/$abi/React.framework" "$app/Contents/Frameworks/React.framework"
  ditto "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi/ReactNativeDependencies.framework" "$app/Contents/Frameworks/ReactNativeDependencies.framework"
  ditto "$hermes_fw/$hermes_abi/hermesvm.framework" "$app/Contents/Frameworks/hermesvm.framework"
  python3 -B "$client_root/desktop/build.py" "$app/Contents/Resources/Desktop"
else
  app="$out/DroverHand Dev.app"
  mkdir -p "$app/Frameworks"
  binary="$app/DroverHandDev"
  rpath="@executable_path/Frameworks"
  cp "$apple_root/Info.plist" "$app/Info.plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleSupportedPlatforms array" "$app/Info.plist"
  /usr/libexec/PlistBuddy -c "Add :CFBundleSupportedPlatforms:0 string $platform" "$app/Info.plist"
  printf 'APPL????' > "$app/PkgInfo"
  ditto "$apple_root/build/main.jsbundle" "$app/main.jsbundle"
  ditto "$sdk/core/React.xcframework/$abi/React.framework" "$app/Frameworks/React.framework"
  ditto "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi/ReactNativeDependencies.framework" "$app/Frameworks/ReactNativeDependencies.framework"
  ditto "$hermes_fw/$hermes_abi/hermesvm.framework" "$app/Frameworks/hermesvm.framework"
fi

objects=()
if [[ $rid == iossimulator-arm64 || $rid == ios-arm64 && -n ${DROVER_APPLE_NOTIFICATION_PROFILE:-} ]]; then
  "$apple_root/NotificationService/build.sh" "$app" "$sdkname" "$target"
fi
run_status=0
# Simulator always includes the widget. Device builds stay without it unless a
# separate RunWidget profile is supplied. Catalyst uses a local notice instead.
if [[ $rid == iossimulator-arm64 ]]; then
  run_status=1
elif [[ $rid == ios-arm64 && -n ${DROVER_APPLE_RUN_WIDGET_PROFILE:-} ]]; then
  python3 "$apple_root/tools/run_widget.py" --host ai.droverhand.client.dev
  run_status=1
elif [[ $rid == maccatalyst-arm64 ]]; then
  if [[ -n ${DROVER_APPLE_RUN_WIDGET_PROFILE:-} ]]; then
    echo "Mac Catalyst does not package RunWidget." >&2
    exit 1
  fi
  run_status=1
fi
if [[ $run_status -eq 1 ]]; then
  "$apple_root/RunStatus/build.sh" "$app" "$obj" "$sdkname" "$target"
  sources+=("$apple_root/RunStatus/DroverRunStatus.mm")
  includes+=(-I "$obj" -DDROVER_RUN_STATUS=1)
  objects+=("$obj/DroverRun.o" "-L$sysroot/usr/lib/swift")
fi
for source in "${sources[@]}"; do
  object="$obj/$(basename "$source" .mm).o"
  xcrun --sdk "$sdkname" clang++ \
    -target "$target" -isysroot "$sysroot" ${catalyst[@]+"${catalyst[@]}"} \
    -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
    -Wno-deprecated-declarations \
    -I "$apple_root" \
    "${includes[@]}" \
    -c "$source" -o "$object"
  objects+=("$object")
done

# Simulator entitlements belong in the simulated executable's Mach-O sections.
# The ad-hoc host signature must not request restricted macOS entitlements.
if [[ $rid == iossimulator-arm64 ]]; then
  entitlements="$apple_root/Simulator.entitlements"
  derq query -f xml -i "$entitlements" -o "$obj/entitlements.der" --raw
  objects+=("-Wl,-sectcreate,__TEXT,__entitlements,$entitlements"
            "-Wl,-sectcreate,__TEXT,__ents_der,$obj/entitlements.der")
fi

xcrun --sdk "$sdkname" clang++ \
  -target "$target" -isysroot "$sysroot" ${catalyst[@]+"${catalyst[@]}"} \
  -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
  "${objects[@]}" \
  "${includes[@]}" \
  -framework AuthenticationServices -framework AVFoundation -framework AVFAudio -framework AudioToolbox -framework ImageIO -framework UniformTypeIdentifiers -framework UIKit -framework Foundation -framework Security -framework CoreGraphics -framework UserNotifications \
  -framework React -framework ReactNativeDependencies -framework hermesvm \
  -ObjC \
  -Wl,-rpath,"$rpath" \
  -o "$binary"

# Use the same notice texts as the release packagers without claiming a release identity.
python3 - "$apple_root" "$app" "$sdk" "$abi" <<'PY'
from pathlib import Path
import sys

root, app, sdk = map(Path, sys.argv[1:4])
sys.path.insert(0, str(root / "tools"))
from apple_release import NOTICE_ASSET, REQUIRED_FRAMEWORKS, load_js_packages, notice_sections
from catalyst_release import desktop_section

mac = (app / "Contents").is_dir()
resources = app / "Contents" / "Resources" if mac else app
packages = load_js_packages(root / "build" / "js-packages.json")
frameworks = [f"{name} ({sys.argv[4]})" for name in REQUIRED_FRAMEWORKS]
text = notice_sections("mac" if mac else "ios", frameworks, packages, sdk)
if mac:
    text += "\n" + desktop_section(app)
(resources / NOTICE_ASSET).write_text(text)
PY

# Simulator Keychain needs an ad-hoc signature and the development access group.
# This uses no Apple account, certificate, or provisioning profile. Device builds
# stay unsigned. Catalyst keeps the toolchain linker signature.
if [[ $rid == iossimulator-arm64 ]]; then
  codesign --force --sign - --timestamp=none "$app/PlugIns/NotificationService.appex"
  codesign --force --sign - --timestamp=none "$app/PlugIns/RunWidget.appex"
  for framework in "$app/Frameworks/"*.framework; do
    codesign --force --sign - --timestamp=none "$framework"
  done
  codesign --force --sign - --timestamp=none \
    --identifier ai.droverhand.client.dev \
    "$app"
  codesign --verify --deep --strict "$app"
fi

python3 "$apple_root/tools/verify-payload.py" "$app"
echo "Built $app"
