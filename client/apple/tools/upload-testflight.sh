#!/bin/bash
# Check a signed IPA and upload it to App Store Connect for TestFlight.
# Opt-in: only the approved job of the apple-preview workflow calls this.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)

if [[ $# -ne 1 ]]; then
  echo "Usage: upload-testflight.sh <signed-ipa>" >&2
  exit 1
fi
ipa=$1
(cd "$(dirname "$ipa")" && shasum -a 256 -c "$(basename "$ipa").sha256")
# Runs every license gate again on the exact file that leaves this Mac.
python3 "$apple_root/tools/testflight_signing.py" check "$ipa"

for name in IOS_ASC_KEY_BASE64 IOS_ASC_KEY_ID IOS_ASC_ISSUER_ID; do
  if [[ -z ${!name:-} ]]; then
    echo "App Store Connect access is incomplete: $name is empty." >&2
    exit 1
  fi
done
# The key ID becomes a file name.
if [[ ! $IOS_ASC_KEY_ID =~ ^[A-Za-z0-9]+$ ]]; then
  echo "IOS_ASC_KEY_ID must hold only letters and digits." >&2
  exit 1
fi
export -n IOS_ASC_KEY_BASE64
umask 077
API_PRIVATE_KEYS_DIR=$(mktemp -d)
export API_PRIVATE_KEYS_DIR
trap 'rm -rf "$API_PRIVATE_KEYS_DIR"' EXIT
printf '%s' "$IOS_ASC_KEY_BASE64" | base64 --decode > "$API_PRIVATE_KEYS_DIR/AuthKey_$IOS_ASC_KEY_ID.p8"
xcrun altool --upload-package "$ipa" --api-key "$IOS_ASC_KEY_ID" --api-issuer "$IOS_ASC_ISSUER_ID"
echo "Uploaded $(basename "$ipa"). App Store Connect still has to process it."
