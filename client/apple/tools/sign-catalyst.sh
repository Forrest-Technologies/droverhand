#!/bin/bash
# Sign the packaged Mac Catalyst candidate with the hardened runtime and write a signed DMG.
# Opt-in: no default build calls this. It does not notarize, staple, or upload.
# codesign asks Apple's timestamp server for a timestamp, which notarization requires.
# The candidate stays unsigned; only a temporary copy is signed.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)

if [[ $# -ne 6 ]]; then
  echo "Usage: sign-catalyst.sh <version> <candidate-dir> <developer-id-profile> <identity-sha1> <keychain> <output-dir>" >&2
  exit 1
fi
version=$1
candidate=$2
profile=$3
identity=$4
keychain=$5
output=$6

tool="$apple_root/tools/catalyst_signing.py"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

python3 "$tool" prepare --version "$version" --app "$candidate/DroverHand.app" \
  --planned "$candidate/Catalyst.entitlements" --profile "$profile" --identity "$identity" \
  --keychain "$keychain" --entitlements-out "$scratch/signing.plist"

app="$scratch/DroverHand.app"
ditto --norsrc --noextattr "$candidate/DroverHand.app" "$app"
# macOS refuses to start an app that claims a Keychain group unless an embedded profile authorizes it.
install -m 0644 "$profile" "$app/Contents/embedded.provisionprofile"

# Inside out: prepare has refused any other code than the frameworks and the desktop helper.
sign=(codesign --force --timestamp --keychain "$keychain" --sign "$identity")
# macOS checks each library of the helper when it loads. The shared name also keeps the program's
# own privacy permissions across updates.
helper=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import DESKTOP_IDENTITY; print(DESKTOP_IDENTITY)' \
  "$apple_root/tools")
python3 "$tool" desktop "$app" > "$scratch/desktop.txt"
while IFS= read -r code; do
  "${sign[@]}" --options runtime --identifier "$helper" "$code"
done < "$scratch/desktop.txt"
for framework in "$app/Contents/Frameworks"/{React,ReactNativeDependencies,hermesvm}.framework; do
  "${sign[@]}" --options runtime "$framework"
done
"${sign[@]}" --options runtime --entitlements "$scratch/signing.plist" "$app"
# A caller's private umask must not reach the installed app. Modes are not signed.
chmod -R u+rwX,go+rX "$app"
python3 "$tool" check "$app" --version "$version"

name=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import dmg_name; print(dmg_name(sys.argv[2], "signed"))' \
  "$apple_root/tools" "$version")
"$apple_root/tools/create-catalyst-dmg.sh" "$app" "$scratch/$name"
"${sign[@]}" "$scratch/$name"
codesign --verify --strict "$scratch/$name"

# Only a disk image whose app passed the final check reaches the output directory.
mkdir -p "$output"
mv "$scratch/$name" "$output/$name"
echo "Signed $output/$name. It is not notarized, and nothing was uploaded."
