#!/usr/bin/env bash
# Stage the release APK that the build signed with the upload key, under its public
# name and with a checksum. Only the APK is read. No keystore, password or push value
# is copied or printed.
set -euo pipefail
if [[ ! ${VERSION_CODE:-} =~ ^[1-9][0-9]*$ ]]; then
  echo "::error::Set VERSION_CODE to a positive whole number."
  exit 1
fi
tools="$ANDROID_HOME/build-tools/37.0.0"
source_apk=${1:-$(dirname "$0")/../app/build/outputs/apk/release/app-release.apk}
expected=$(tr -d '\r\n' <<< "${ANDROID_PLAY_UPLOAD_CERT_SHA256:-}" | tr '[:upper:]' '[:lower:]')
if [[ ! $expected =~ ^[0-9a-f]{64}$ ]]; then
  echo "::error::Set ANDROID_PLAY_UPLOAD_CERT_SHA256 to the 64 hex digit upload certificate SHA-256."
  exit 1
fi
if [[ ! -f $source_apk ]]; then
  echo "::error::The release APK was not found."
  exit 1
fi
# The source stamp identifies a store and must never count as an app signing certificate.
signers=$("$tools/apksigner" verify --print-certs "$source_apk")
actual=$(awk '/ certificate SHA-256 digest: / && !/^Source Stamp Signer:/ {sub(/\r$/, ""); print tolower($NF)}' <<< "$signers" | sort -u)
if [[ $actual != "$expected" ]]; then
  echo "::error::Direct APK signer does not match the upload certificate."
  exit 1
fi
mkdir direct-apk
apk="droverhand-direct-$VERSION_CODE.apk"
cp "$source_apk" "direct-apk/$apk"
cd direct-apk
sha256sum "$apk" > "$apk.sha256"
