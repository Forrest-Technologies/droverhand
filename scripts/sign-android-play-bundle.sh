#!/usr/bin/env bash
set -euo pipefail

input=${1:?Path to unsigned AAB required}
output=${2:?Path to signed AAB required}
export LC_ALL=C
if [[ -z "${KEYSTORE_BASE64:-}" || -z "${KEYSTORE_PASSWORD:-}" || ! "${CERT_SHA256:-}" =~ ^[[:xdigit:]]{64}$ ]]; then
  echo "Set the Play upload keystore, password and SHA-256 certificate fingerprint." >&2
  exit 1
fi

signing_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/drover-play.XXXXXX")
trap 'rm -r "$signing_dir"' EXIT
umask 077
key="$signing_dir/upload.p12"
printf '%s' "$KEYSTORE_BASE64" | base64 --decode > "$key"
jarsigner -keystore "$key" -storetype PKCS12 -storepass:env KEYSTORE_PASSWORD \
  -signedjar "$signing_dir/signed.aab" "$input" droverhand-play-upload
jarsigner -verify -strict -keystore "$key" -storetype PKCS12 -storepass:env KEYSTORE_PASSWORD \
  "$signing_dir/signed.aab" droverhand-play-upload
actual=$(keytool -printcert -jarfile "$signing_dir/signed.aab" |
  awk '/SHA256:/ { gsub(":", "", $2); print tolower($2) }' | sort -u)
expected=$(printf '%s' "$CERT_SHA256" | tr '[:upper:]' '[:lower:]')
if [[ "$actual" != "$expected" ]]; then
  echo "The bundle certificate does not match the configured Play upload certificate." >&2
  exit 1
fi

mv "$signing_dir/signed.aab" "$output"
