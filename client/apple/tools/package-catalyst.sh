#!/bin/bash
# Build an unsigned Mac Catalyst release candidate for ai.droverhand.client.
# Does not sign, notarize, upload, or talk to Apple. Development builds stay on tools/build.sh.
# tools/release-catalyst.sh is the separate, opt-in path that signs.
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
  echo "This candidate stays unsigned. Use release-catalyst.sh to sign." >&2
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
rm -rf "$work" "$output_dir/DroverHand.app" "$output_dir/Catalyst.entitlements"
mkdir -p "$obj"

hermesc=$(drover_hermesc "$sdk")
(cd "$client_root" && node bundle.cjs ios --entry index.apple.js --apple-host \
  --out "$apple_root/build/main.js" \
  --packages-out "$work/js-packages.json")
"$hermesc" -O -w -emit-binary -out "$apple_root/build/main.jsbundle" "$apple_root/build/main.js"

if [[ -n ${DROVER_APPLE_RUN_WIDGET_PROFILE:-} ]]; then
  echo "Mac Catalyst does not package RunWidget." >&2
  exit 1
fi
sources=("$apple_root/main.mm" "$apple_root/Host.mm" "$apple_root/Bridge.mm" "$apple_root/Keychain.mm" "$apple_root/UpgradeSession.mm" "$apple_root/RunStatus/DroverRunStatusNotice.mm" "$apple_root/Desktop/DroverDesktop.mm" "$apple_root/Desktop/DroverDesktopHelper.mm")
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
catalyst=(
  -iframework "$sysroot/System/iOSSupport/System/Library/Frameworks"
  -isystem "$sysroot/System/iOSSupport/usr/include"
)

app="$output_dir/DroverHand.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Frameworks" "$app/Contents/Resources"
binary="$app/Contents/MacOS/DroverHand"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from catalyst_release import write_info_plist; write_info_plist(Path(sys.argv[2]), sys.argv[3])' \
  "$apple_root/tools" "$app/Contents/Info.plist" "$version"

objects=()
"$apple_root/RunStatus/build.sh" "$app" "$obj" "$sdkname" "$target"
sources+=("$apple_root/RunStatus/DroverRunStatus.mm")
includes+=(-I "$obj" -DDROVER_RUN_STATUS=1)
objects+=("$obj/DroverRun.o" "-L$sysroot/usr/lib/swift")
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
printf 'APPL????' > "$app/Contents/PkgInfo"
ditto "$apple_root/build/main.jsbundle" "$app/Contents/Resources/main.jsbundle"
ditto "$sdk/core/React.xcframework/$abi/React.framework" "$app/Contents/Frameworks/React.framework"
ditto "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework/$abi/ReactNativeDependencies.framework" "$app/Contents/Frameworks/ReactNativeDependencies.framework"
PYTHONPATH="$apple_root/tools" python3 -B - "$app/Contents/Frameworks" <<'PYTHON'
import sys
from pathlib import Path
from catalyst_release import restore_framework_links

for name in ("React.framework", "ReactNativeDependencies.framework"):
    restore_framework_links(Path(sys.argv[1]) / name)
PYTHON
ditto "$hermes_fw/$hermes_abi/hermesvm.framework" "$app/Contents/Frameworks/hermesvm.framework"
ditto "$apple_root/PrivacyInfo.xcprivacy" "$app/Contents/Resources/PrivacyInfo.xcprivacy"
install -m 0644 "$repo_root/assets/brandkit/03-platforms/macos/DroverHand.icns" "$app/Contents/Resources/DroverHand.icns"
python3 -B "$client_root/desktop/build.py" "$app/Contents/Resources/Desktop"

xcrun --sdk "$sdkname" clang++ \
  -target "$target" -isysroot "$sysroot" "${catalyst[@]}" \
  -std=c++20 -fobjc-arc -O2 -Wall -Wextra -Werror \
  "${objects[@]}" \
  "${includes[@]}" \
  -framework AuthenticationServices -framework AVFoundation -framework AVFAudio -framework AudioToolbox -framework ImageIO -framework UniformTypeIdentifiers -framework UIKit -framework Foundation -framework Security -framework CoreGraphics -framework UserNotifications \
  -framework React -framework ReactNativeDependencies -framework hermesvm \
  -ObjC \
  -Wl,-rpath,"@executable_path/../Frameworks" \
  -o "$binary"

python3 "$apple_root/tools/package-catalyst-notices.py" \
  --version "$version" \
  --js-packages "$work/js-packages.json" \
  --app "$app"
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from catalyst_release import write_entitlements; write_entitlements(Path(sys.argv[2]))' \
  "$apple_root/tools" "$output_dir/Catalyst.entitlements"

python3 "$apple_root/tools/verify-catalyst.py" "$app" --version "$version" --require-unsigned \
  --entitlements "$output_dir/Catalyst.entitlements"

# Run the signing inventory before requesting approval, while the candidate is still unsigned.
PYTHONPATH="$apple_root/tools" python3 -B -c 'import sys; from pathlib import Path; from catalyst_signing import inspect_code; inspect_code(Path(sys.argv[1]))' "$app"

dmg_name=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import dmg_name; print(dmg_name(sys.argv[2], "unsigned", sys.argv[3]))' \
  "$apple_root/tools" "$version" "$architecture")
dmg="$output_dir/$dmg_name"
"$apple_root/tools/create-catalyst-dmg.sh" "$app" "$dmg"
(cd "$output_dir" && shasum -a 256 "$dmg_name" > "$dmg_name.sha256")

rm -rf "$obj" "$apple_root/build/main.js"
echo "Built unsigned Catalyst candidate $app"
echo "Distribution remains closed. Run python3 tools/preflight-catalyst.py --app $app --version $version --require-unsigned --entitlements $output_dir/Catalyst.entitlements"
printf '%s\n' "$dmg"
