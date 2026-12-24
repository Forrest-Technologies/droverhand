#!/bin/bash
# Build an unsigned production-identity iOS staging app for TestFlight preflight.
# Does not sign, upload, or talk to Apple. Development builds stay on tools/build.sh.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
repo_root=$(cd "$client_root/.." && pwd)
# shellcheck source=sdk.sh
source "$apple_root/tools/sdk.sh"

version=${1:-}
build=${2:-}
if [[ -z $version || -z $build ]]; then
  echo "Usage: package-testflight.sh <marketing-version> <build-number>" >&2
  exit 1
fi
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from apple_release import require_version; require_version(sys.argv[2], sys.argv[3])' \
  "$apple_root/tools" "$version" "$build"
python3 "$apple_root/tools/apple_push_config.py"
python3 "$apple_root/tools/run_widget.py" --host ai.droverhand.client

sdk=$(drover_apple_sdk)
drover_require_sdk "$sdk"
sdkname=iphoneos
abi=ios-arm64
hermes_abi=ios-arm64
target=arm64-apple-ios17.0
platform=iPhoneOS
sysroot=$(xcrun --sdk "$sdkname" --show-sdk-path)

out="$apple_root/build/testflight"
obj="$out/obj"
rm -rf "$out"
mkdir -p "$obj" "$out/icons"

hermesc=$(drover_hermesc "$sdk")
(cd "$client_root" && node bundle.cjs ios --entry index.apple.js --apple-host \
  --out "$apple_root/build/main.js" \
  --packages-out "$out/js-packages.json")
"$hermesc" -O -w -emit-binary -out "$apple_root/build/main.jsbundle" "$apple_root/build/main.js"

sources=("$apple_root/main.mm" "$apple_root/Host.mm" "$apple_root/Bridge.mm" "$apple_root/Keychain.mm" "$apple_root/UpgradeSession.mm" "$apple_root/RunStatus/DroverRunStatusNotice.mm")
shopt -s nullglob
for extra in "$apple_root"/Networking/*.mm "$apple_root"/Media/*.mm "$apple_root"/Files/*.mm "$apple_root"/Push/*.mm "$apple_root"/Sharing/*.mm; do
  sources+=("$extra")
done
shopt -u nullglob

hermes_fw="$sdk/hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework"
includes=(
  -isystem "$sdk/core/ReactNativeHeaders.xcframework/$abi/Headers"
  -isystem "$sdk/core/React.xcframework/$abi/React.framework/Headers"
  -isystem "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependenciesHeaders.xcframework/$abi/Headers"
  -F "$sdk/core/React.xcframework/$abi"
  -F "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi"
  -F "$hermes_fw/$hermes_abi"
)

app="$out/DroverHand.app"
mkdir -p "$app/Frameworks"
# Copy Info.plist before compiling so an opted-in widget can match host versions.
cp "$apple_root/Info.production.plist" "$app/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$app/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $build" "$app/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleSupportedPlatforms array" "$app/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleSupportedPlatforms:0 string $platform" "$app/Info.plist"

objects=()
if [[ -n ${DROVER_APPLE_NOTIFICATION_PROFILE:-} || ${DROVER_APPLE_NOTIFICATION_SERVICE:-} == true ]]; then
  "$apple_root/NotificationService/build.sh" "$app" "$sdkname" "$target"
fi
if [[ -n ${DROVER_APPLE_RUN_WIDGET_PROFILE:-} ]]; then
  "$apple_root/RunStatus/build.sh" "$app" "$obj" "$sdkname" "$target"
  sources+=("$apple_root/RunStatus/DroverRunStatus.mm")
  includes+=(-I "$obj" -DDROVER_RUN_STATUS=1)
  objects+=("$obj/DroverRun.o" "-L$sysroot/usr/lib/swift")
fi
for source in "${sources[@]}"; do
  object="$obj/$(basename "$source" .mm).o"
  xcrun --sdk "$sdkname" clang++ \
    -target "$target" -isysroot "$sysroot" \
    -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
    -Wno-deprecated-declarations \
    -I "$apple_root" \
    "${includes[@]}" \
    -c "$source" -o "$object"
  objects+=("$object")
done

binary="$app/DroverHand"
printf 'APPL????' > "$app/PkgInfo"
ditto "$apple_root/build/main.jsbundle" "$app/main.jsbundle"
ditto "$sdk/core/React.xcframework/$abi/React.framework" "$app/Frameworks/React.framework"
ditto "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi/ReactNativeDependencies.framework" "$app/Frameworks/ReactNativeDependencies.framework"
ditto "$hermes_fw/$hermes_abi/hermesvm.framework" "$app/Frameworks/hermesvm.framework"
ditto "$apple_root/PrivacyInfo.xcprivacy" "$app/PrivacyInfo.xcprivacy"

icon_src="$repo_root/assets/brandkit/03-platforms/ios/AppIcon.appiconset"
assets="$obj/Assets.xcassets"
mkdir -p "$assets/AppIcon.appiconset"
cp "$icon_src/Contents.json" "$icon_src/AppIcon-1024.png" "$assets/AppIcon.appiconset/"
printf '%s\n' '{"info":{"author":"xcode","version":1}}' > "$assets/Contents.json"
xcrun actool --compile "$out/icons" --platform iphoneos --minimum-deployment-target 17.0 \
  --app-icon AppIcon --output-partial-info-plist "$obj/icon.plist" \
  --enable-on-demand-resources NO --target-device iphone --target-device ipad \
  "$assets" >/dev/null
ditto "$out/icons/Assets.car" "$app/Assets.car"
ditto "$out/icons/AppIcon60x60@2x.png" "$app/AppIcon60x60@2x.png"
ditto "$out/icons/AppIcon76x76@2x~ipad.png" "$app/AppIcon76x76@2x~ipad.png"
python3 - "$app/Info.plist" "$obj/icon.plist" <<'PY'
import plistlib
import sys
from pathlib import Path
info_path = Path(sys.argv[1])
partial_path = Path(sys.argv[2])
info = plistlib.loads(info_path.read_bytes())
partial = plistlib.loads(partial_path.read_bytes())
info.update(partial)
info_path.write_bytes(plistlib.dumps(info, fmt=plistlib.FMT_XML))
PY

xcrun --sdk "$sdkname" clang++ \
  -target "$target" -isysroot "$sysroot" \
  -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
  "${objects[@]}" \
  "${includes[@]}" \
  -framework AuthenticationServices -framework AVFoundation -framework AVFAudio -framework AudioToolbox -framework ImageIO -framework UniformTypeIdentifiers -framework UIKit -framework Foundation -framework Security -framework CoreGraphics -framework UserNotifications \
  -framework React -framework ReactNativeDependencies -framework hermesvm \
  -ObjC \
  -Wl,-rpath,"@executable_path/Frameworks" \
  -o "$binary"

python3 "$apple_root/tools/package-notices.py" \
  --version "$version" --build "$build" \
  --js-packages "$out/js-packages.json" \
  --app "$app"
python3 "$apple_root/tools/apple_push_config.py" --apply \
  --info-plist "$app/Info.plist" \
  --entitlements-out "$out/Release.entitlements"

# Keep the staging payload small: drop object files and the unpacked icon catalog.
rm -rf "$obj" "$out/icons" "$apple_root/build/main.js"

python3 "$apple_root/tools/verify-testflight.py" "$app" --version "$version" --build "$build" --require-unsigned
echo "Built unsigned staging app $app"
echo "Distribution remains closed. Run python3 tools/preflight-distribution.py --app build/testflight/DroverHand.app --version $version --build $build --require-unsigned"
