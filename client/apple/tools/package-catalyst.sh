#!/bin/bash
# Build an unsigned Mac Catalyst release candidate for com.forresttechnologies.drover.client.
# Does not sign, notarize, upload, or talk to Apple. Development builds stay on tools/build.sh.
# Default Mac DMG packaging stays on scripts/package-desktop-macos.sh.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)
repo_root=$(cd "$client_root/.." && pwd)
# shellcheck source=sdk.sh
source "$apple_root/tools/sdk.sh"

output_dir=${1:-}
version=${2:-}
if [[ -z $output_dir || -z $version ]]; then
  echo "Usage: package-catalyst.sh <output-dir> <version>" >&2
  exit 1
fi
if [[ $# -gt 2 ]]; then
  echo "This candidate stays unsigned. A signing identity is a later macos-finalize step." >&2
  exit 1
fi
for secret in MACOS_CERTIFICATE_BASE64 MACOS_CERTIFICATE_PASSWORD APPLE_NOTARY_KEY_BASE64 APPLE_NOTARY_KEY_ID APPLE_NOTARY_ISSUER_ID; do
  if [[ -n "${!secret:-}" ]]; then
    echo "Catalyst packaging refuses signing secrets. Leave $secret unset." >&2
    exit 1
  fi
done

python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import parse_macos_version; parse_macos_version(sys.argv[2])' \
  "$apple_root/tools" "$version"

sdk=$(drover_apple_sdk)
drover_require_sdk "$sdk"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from catalyst_release import require_catalyst_slices; require_catalyst_slices(Path(sys.argv[2]))' \
  "$apple_root/tools" "$sdk"

sdkname=macosx
abi=ios-arm64_x86_64-maccatalyst
hermes_abi=ios-arm64_x86_64-maccatalyst
target=arm64-apple-ios17.0-macabi
sysroot=$(xcrun --sdk "$sdkname" --show-sdk-path)

case "$(uname -m)" in
  arm64) architecture=arm64 ;;
  x86_64) architecture=x64 ;;
  *) echo "unsupported macOS architecture" >&2; exit 1 ;;
esac

mkdir -p "$output_dir"
output_dir=$(cd "$output_dir" && pwd)
work="$apple_root/build/catalyst"
obj="$work/obj"
rm -rf "$work" "$output_dir/DroverHand.app" "$output_dir/Catalyst.entitlements" \
  "$output_dir/catalyst-handoff.json" "$output_dir/catalyst-app.tar.gz"
mkdir -p "$obj"

hermesc=$(drover_hermesc "$sdk")
(cd "$client_root" && node bundle.cjs ios --entry index.apple.js --apple-host \
  --out "$apple_root/build/main.js" \
  --packages-out "$work/js-packages.json")
"$hermesc" -O -w -emit-binary -out "$apple_root/build/main.jsbundle" "$apple_root/build/main.js"

sources=("$apple_root/main.mm" "$apple_root/Host.mm" "$apple_root/Bridge.mm" "$apple_root/Keychain.mm" "$apple_root/UpgradeSession.mm")
shopt -s nullglob
for extra in "$apple_root"/Networking/*.mm "$apple_root"/Media/*.mm "$apple_root"/Files/*.mm "$apple_root"/Push/*.mm; do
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
catalyst=(
  -iframework "$sysroot/System/iOSSupport/System/Library/Frameworks"
  -isystem "$sysroot/System/iOSSupport/usr/include"
)

objects=()
for source in "${sources[@]}"; do
  object="$obj/$(basename "$source" .mm).o"
  xcrun --sdk "$sdkname" clang++ \
    -target "$target" -isysroot "$sysroot" "${catalyst[@]}" \
    -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
    -Wno-deprecated-declarations \
    -I "$apple_root" \
    "${includes[@]}" \
    -c "$source" -o "$object"
  objects+=("$object")
done

app="$output_dir/DroverHand.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Frameworks" "$app/Contents/Resources"
binary="$app/Contents/MacOS/DroverHand"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from catalyst_release import write_info_plist; write_info_plist(Path(sys.argv[2]), sys.argv[3])' \
  "$apple_root/tools" "$app/Contents/Info.plist" "$version"
printf 'APPL????' > "$app/Contents/PkgInfo"
ditto "$apple_root/build/main.jsbundle" "$app/Contents/Resources/main.jsbundle"
ditto "$sdk/core/React.xcframework/$abi/React.framework" "$app/Contents/Frameworks/React.framework"
ditto "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi/ReactNativeDependencies.framework" "$app/Contents/Frameworks/ReactNativeDependencies.framework"
ditto "$hermes_fw/$hermes_abi/hermesvm.framework" "$app/Contents/Frameworks/hermesvm.framework"
ditto "$apple_root/PrivacyInfo.xcprivacy" "$app/Contents/Resources/PrivacyInfo.xcprivacy"
install -m 0644 "$repo_root/assets/brandkit/03-platforms/macos/DroverHand.icns" "$app/Contents/Resources/DroverHand.icns"

xcrun --sdk "$sdkname" clang++ \
  -target "$target" -isysroot "$sysroot" "${catalyst[@]}" \
  -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
  "${objects[@]}" \
  "${includes[@]}" \
  -framework AVFoundation -framework AVFAudio -framework AudioToolbox -framework ImageIO -framework UniformTypeIdentifiers -framework UIKit -framework Foundation -framework Security -framework CoreGraphics -framework UserNotifications \
  -framework React -framework ReactNativeDependencies -framework hermesvm \
  -ObjC \
  -Wl,-rpath,"@executable_path/../Frameworks" \
  -o "$binary"

python3 "$apple_root/tools/package-catalyst-notices.py" \
  --version "$version" \
  --js-packages "$work/js-packages.json" \
  --app "$app"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from catalyst_release import write_entitlements, write_handoff; write_entitlements(Path(sys.argv[2])); write_handoff(Path(sys.argv[3]), sys.argv[4], sys.argv[5])' \
  "$apple_root/tools" "$output_dir/Catalyst.entitlements" "$output_dir/catalyst-handoff.json" "$version" "$architecture"

python3 "$apple_root/tools/verify-catalyst.py" "$app" --version "$version" --require-unsigned \
  --entitlements "$output_dir/Catalyst.entitlements"

dmg_name=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import dmg_name; print(dmg_name(sys.argv[2], "unsigned", sys.argv[3]))' \
  "$apple_root/tools" "$version" "$architecture")
dmg="$output_dir/$dmg_name"
stage="$work/dmg"
rm -rf "$stage"
mkdir -p "$stage"
cp -R "$app" "$stage/DroverHand.app"
ln -s /Applications "$stage/Applications"
for attempt in 1 2 3 4; do
  if hdiutil create -volname DroverHand -srcfolder "$stage" -ov -format UDZO "$dmg" >&2; then
    break
  fi
  if ((attempt == 4)); then
    echo "hdiutil create failed $attempt times" >&2
    exit 1
  fi
  echo "hdiutil create failed; trying again in $((attempt * 5)) s" >&2
  sleep $((attempt * 5))
done
(cd "$output_dir" && shasum -a 256 "$dmg_name" > "$dmg_name.sha256")
tar -C "$output_dir" -czf "$output_dir/catalyst-app.tar.gz" DroverHand.app Catalyst.entitlements catalyst-handoff.json

rm -rf "$obj" "$work/dmg" "$apple_root/build/main.js"
echo "Built unsigned Catalyst candidate $app"
echo "Distribution remains closed. Run python3 tools/preflight-catalyst.py --app $app --version $version --require-unsigned --entitlements $output_dir/Catalyst.entitlements"
printf '%s\n' "$dmg"
