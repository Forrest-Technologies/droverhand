#!/bin/bash
# Sign the packaged React staging app for TestFlight and write a checked IPA.
# Opt-in: no default build calls this. It never uploads or contacts Apple.
# The staging app stays unsigned; only a temporary copy is signed.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)

if [[ $# -ne 6 ]]; then
  echo "Usage: sign-testflight.sh <marketing-version> <build-number> <profile> <identity-sha1> <keychain> <output-dir>" >&2
  exit 1
fi
version=$1
build=$2
profile=$3
identity=$4
keychain=$5
output=$6

tool="$apple_root/tools/testflight_signing.py"
staged="$apple_root/build/testflight/DroverHand.app"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

python3 "$tool" prepare --version "$version" --build "$build" --app "$staged" \
  --profile "$profile" --identity "$identity" --keychain "$keychain" \
  --entitlements-out "$scratch/signing.plist"

mkdir "$scratch/Payload"
app="$scratch/Payload/DroverHand.app"
ditto --norsrc --noextattr "$staged" "$app"
python3 "$tool" stamp "$app"
cp "$profile" "$app/embedded.mobileprovision"

# Inside out: prepare has refused any code outside the app and its frameworks.
# App Store signing needs no secure timestamp, so signing stays offline.
sign=(codesign --force --timestamp=none --keychain "$keychain" --sign "$identity")
for framework in "$app/Frameworks"/{React,ReactNativeDependencies,hermesvm}.framework; do
  "${sign[@]}" "$framework"
done
"${sign[@]}" --entitlements "$scratch/signing.plist" "$app"
# A caller's private umask must not reach the installed app. Modes are not signed.
chmod -R u+rwX,go+rX "$scratch/Payload"

ipa="drover-ios-$version-$build.ipa"
ditto -c -k --norsrc --noextattr --keepParent "$scratch/Payload" "$scratch/$ipa"
python3 "$tool" check "$scratch/$ipa"

# Only an IPA that passed the final check reaches the output directory.
mkdir -p "$output"
mv "$scratch/$ipa" "$output/$ipa"
(
  cd "$output"
  shasum -a 256 "$ipa" > "$ipa.sha256"
)
echo "Signed $output/$ipa. Nothing was uploaded."
