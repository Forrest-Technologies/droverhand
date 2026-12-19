#!/bin/bash
# Upload a signed Mac DMG to Apple's notary service, staple the ticket, and check Gatekeeper.
# Opt-in: no default build calls this. It uploads the disk image and nothing else.
# The credential stays in the Keychain. Create it once with: xcrun notarytool store-credentials
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)

if [[ $# -ne 4 && $# -ne 5 ]]; then
  echo "Usage: notarize-catalyst.sh <version> <signed-dmg> <notarytool-keychain-profile> <output-dir> [credential-keychain]" >&2
  exit 1
fi
version=$1
signed=$2
notary=$3
output=$4
credential=(--keychain-profile "$notary")
if [[ $# -eq 5 ]]; then
  credential+=(--keychain "$5")
fi

tool="$apple_root/tools/catalyst_signing.py"
python3 "$tool" gate
scratch=$(mktemp -d)
mount="$scratch/mount"
mkdir "$mount"
cleanup() {
  hdiutil detach "$mount" >/dev/null 2>&1 || true
  # If the image is still mounted, leave its folder alone.
  rmdir "$mount" 2>/dev/null && rm -rf "$scratch"
}
trap cleanup EXIT

name=$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from catalyst_release import dmg_name; print(dmg_name(sys.argv[2], "signed-notarized"))' \
  "$apple_root/tools" "$version")
dmg="$scratch/$name"
cp "$signed" "$dmg"

# Check the exact image before anything leaves this Mac.
codesign --verify --strict "$dmg"
hdiutil attach "$dmg" -readonly -nobrowse -mountpoint "$mount" >/dev/null
python3 "$tool" check "$mount/DroverHand.app" --version "$version"
hdiutil detach "$mount" >/dev/null

xcrun notarytool submit "$dmg" "${credential[@]}" --wait --output-format json > "$scratch/result.json"
result=$(python3 -c 'import json, sys; result = json.load(open(sys.argv[1])); print(result["status"], result["id"])' "$scratch/result.json")
if [[ ${result%% *} != Accepted ]]; then
  echo "Apple did not accept the disk image: $result" >&2
  xcrun notarytool log "${result##* }" "${credential[@]}" >&2 || true
  exit 1
fi
xcrun stapler staple "$dmg"
xcrun stapler validate "$dmg"
spctl --assess --type open --context context:primary-signature "$dmg"

mkdir -p "$output"
mv "$dmg" "$output/$name"
(
  cd "$output"
  shasum -a 256 "$name" > "$name.sha256"
)
echo "Notarized $output/$name. It was not published."
