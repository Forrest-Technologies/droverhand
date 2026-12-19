#!/bin/bash
# Build, package and sign the iOS app for TestFlight on a maintainer's Mac.
# Opt-in: nothing calls this. Every gate runs before the build. It never uploads.
set -euo pipefail
tools=$(cd "$(dirname "$0")" && pwd)

if [[ $# -ne 6 ]]; then
  echo "Usage: release-testflight.sh <marketing-version> <build-number> <profile> <identity-sha1> <keychain> <output-dir>" >&2
  exit 1
fi
python3 "$tools/testflight_signing.py" gate --build
"$tools/package-testflight.sh" "$1" "$2"
"$tools/sign-testflight.sh" "$@"
