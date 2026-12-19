#!/bin/bash
# Build, package and sign the Mac app on a maintainer's Mac. Notarizes only when given a notary profile.
# Opt-in: nothing calls this. Every gate runs before the build. It never publishes.
set -euo pipefail
tools=$(cd "$(dirname "$0")" && pwd)

if [[ $# -ne 5 && $# -ne 6 ]]; then
  echo "Usage: release-catalyst.sh <version> <developer-id-profile> <identity-sha1> <keychain> <output-dir> [notarytool-keychain-profile]" >&2
  exit 1
fi
version=$1
output=$5
candidate="$tools/../build/catalyst-release"
python3 "$tools/catalyst_signing.py" gate --build
rm -rf "$candidate"
"$tools/package-catalyst.sh" "$candidate" "$version"
"$tools/sign-catalyst.sh" "$version" "$candidate" "$2" "$3" "$4" "$output"
if [[ $# -eq 6 ]]; then
  "$tools/notarize-catalyst.sh" "$version" "$output/drover-macos-arm64-$version-signed.dmg" "$6" "$output"
fi
