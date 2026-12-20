#!/usr/bin/env bash
# Signs and verifies the native companion release APK with the DroverHand Android
# release key. The build step deliberately produces an unsigned APK; only this
# script runs in the protected signing environment (ADR 0045).
#
# Inputs come from the environment and never from arguments:
#   ANDROID_KEYSTORE_BASE64 or ANDROID_KEYSTORE_FILE
#   ANDROID_KEYSTORE_PASSWORD
#   ANDROID_SIGNING_KEY_ALIAS
#   ANDROID_SIGNING_CERT_SHA256   (64 hex digits, lowercase or uppercase)
#
# Usage:
#   tools/sign-release-apk.sh <unsigned.apk> [signed.apk]
#
# On Windows run from Git Bash with JAVA_HOME and ANDROID_HOME set.
set -euo pipefail

readonly APKSIGNER_VERSION="36.0.0"

fail() {
  echo "sign-release-apk: $*" >&2
  exit 1
}

[[ $# -ge 1 && $# -le 2 ]] || fail "usage: sign-release-apk.sh <unsigned.apk> [signed.apk]"
input=$1
output=${2:-release/droverhand-companion.apk}
[[ -f "$input" ]] || fail "the unsigned APK was not found: $input"

android_home=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
[[ -n "$android_home" ]] || fail "set ANDROID_HOME to the Android SDK."
build_tools="$android_home/build-tools/$APKSIGNER_VERSION"
zipalign_bin="$build_tools/zipalign"
[[ -f "$zipalign_bin" ]] || zipalign_bin="$build_tools/zipalign.exe"
apksigner_bin="$build_tools/apksigner"
[[ -f "$apksigner_bin" ]] || apksigner_bin="$build_tools/apksigner.bat"
[[ -f "$zipalign_bin" ]] || fail "Android build-tools $APKSIGNER_VERSION (zipalign) was not found."
[[ -f "$apksigner_bin" ]] || fail "Android build-tools $APKSIGNER_VERSION (apksigner) was not found."

native_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi
}

keystore_password=${ANDROID_KEYSTORE_PASSWORD:-}
key_alias=${ANDROID_SIGNING_KEY_ALIAS:-}
cert_sha256=$(printf '%s' "${ANDROID_SIGNING_CERT_SHA256:-}" | tr -d '\r\n')
[[ -n "$keystore_password" ]] || fail "set ANDROID_KEYSTORE_PASSWORD."
[[ -n "$key_alias" ]] || fail "set ANDROID_SIGNING_KEY_ALIAS."
[[ "$cert_sha256" =~ ^[[:xdigit:]]{64}$ ]] || fail "set ANDROID_SIGNING_CERT_SHA256 to the release certificate SHA-256."
expected_sha256=$(printf '%s' "$cert_sha256" | tr '[:upper:]' '[:lower:]')

work_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/drover-companion.XXXXXX")
trap 'rm -rf "$work_dir"' EXIT
umask 077

keystore_file=${ANDROID_KEYSTORE_FILE:-}
if [[ -n "${ANDROID_KEYSTORE_BASE64:-}" ]]; then
  keystore_file="$work_dir/release.p12"
  printf '%s' "$ANDROID_KEYSTORE_BASE64" | base64 --decode > "$keystore_file"
elif [[ -n "$keystore_file" ]]; then
  [[ "$keystore_file" = /* || "$keystore_file" =~ ^[A-Za-z]:[/\\] ]] || keystore_file="$(pwd)/$keystore_file"
  [[ -f "$keystore_file" ]] || fail "the release keystore was not found."
else
  fail "set ANDROID_KEYSTORE_BASE64 or ANDROID_KEYSTORE_FILE."
fi

mkdir -p "$(dirname "$output")"
aligned="$work_dir/aligned.apk"
"$zipalign_bin" -P 16 -f 4 "$(native_path "$input")" "$(native_path "$aligned")"

"$apksigner_bin" sign \
  --ks "$(native_path "$keystore_file")" \
  --ks-type PKCS12 \
  --ks-key-alias "$key_alias" \
  --ks-pass env:ANDROID_KEYSTORE_PASSWORD \
  --key-pass env:ANDROID_KEYSTORE_PASSWORD \
  --v4-signing-enabled false \
  --out "$(native_path "$output")" \
  "$(native_path "$aligned")"

"$zipalign_bin" -c -P 16 -v 4 "$(native_path "$output")" >/dev/null
verified=$("$apksigner_bin" verify --print-certs "$(native_path "$output")")
actual=$(printf '%s\n' "$verified" |
  awk '/Signer.*certificate SHA-256 digest:/ { print tolower($NF) }' |
  sort -u)
[[ "$actual" == "$expected_sha256" ]] || fail "the signed APK certificate does not match ANDROID_SIGNING_CERT_SHA256."

(
  cd "$(dirname "$output")"
  sha256sum "$(basename "$output")" > "$(basename "$output").sha256"
)
echo "Verified signed companion APK: $output"
echo "certificateSha256Matches=true"
