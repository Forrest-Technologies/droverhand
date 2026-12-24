#!/bin/bash
# Sign one packaged candidate on a hosted runner, then delete the signing material.
# The Mac app is also notarized. The gates run before a secret is written to disk.
# On your own Mac, use release-testflight.sh or release-catalyst.sh with a Keychain instead.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
tools="$apple_root/tools"

case "${1:-}:$#" in
  ios:4) kind="Apple Distribution"; gate=testflight_signing.py ;;
  mac:3) kind="Developer ID Application"; gate=catalyst_signing.py ;;
  *)
    echo "Usage: ci-sign.sh ios <marketing-version> <build-number> <output-dir> | ci-sign.sh mac <version> <output-dir>" >&2
    exit 1
    ;;
esac
platform=$1
version=$2
if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_ENVIRONMENT:-} != github-hosted ]]; then
  echo "ci-sign.sh changes the keychain search list. It runs only on a GitHub-hosted runner." >&2
  exit 1
fi
python3 "$tools/$gate" gate

required=(CERTIFICATE_BASE64 CERTIFICATE_PASSWORD PROFILE_BASE64)
if [[ $platform == mac ]]; then
  required+=(NOTARY_KEY_BASE64 NOTARY_KEY_ID NOTARY_ISSUER_ID)
fi
for name in "${required[@]}"; do
  if [[ -z ${!name:-} ]]; then
    echo "Signing material is incomplete: $name is empty." >&2
    exit 1
  fi
  # Keep each value in this shell. The tools below do not need it in their environment.
  export -n "${name?}"
done

umask 077
scratch=$(mktemp -d)
keychain="$scratch/signing.keychain-db"
cleanup() {
  security delete-keychain "$keychain" >/dev/null 2>&1 || true
  rm -rf "$scratch"
}
trap cleanup EXIT

printf '%s' "$CERTIFICATE_BASE64" | base64 --decode > "$scratch/certificate.p12"
printf '%s' "$PROFILE_BASE64" | base64 --decode > "$scratch/profile"
if [[ $platform == ios && -n ${NOTIFICATION_PROFILE_BASE64:-} ]]; then
  export DROVER_APPLE_NOTIFICATION_PROFILE="$scratch/notification.mobileprovision"
  printf '%s' "$NOTIFICATION_PROFILE_BASE64" | base64 --decode > "$DROVER_APPLE_NOTIFICATION_PROFILE"
  unset NOTIFICATION_PROFILE_BASE64
fi
password=$(openssl rand -hex 24)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 7200 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security import "$scratch/certificate.p12" -k "$keychain" -P "$CERTIFICATE_PASSWORD" -T /usr/bin/codesign
rm "$scratch/certificate.p12"
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain" >/dev/null
# codesign builds the certificate chain from the search list.
security list-keychains -d user -s "$keychain" login.keychain-db

identity=$(security find-identity -v -p codesigning "$keychain" | awk -v kind="\"$kind: " 'index($0, kind) { print $2 }')
if [[ ! $identity =~ ^[0-9A-F]{40}$ ]]; then
  echo "The certificate must hold exactly one valid $kind identity." >&2
  exit 1
fi
umask 022

if [[ $platform == ios ]]; then
  "$tools/sign-testflight.sh" "$version" "$3" "$scratch/profile" "$identity" "$keychain" "$4"
  exit
fi
"$tools/sign-catalyst.sh" "$version" "$apple_root/build/catalyst-release" "$scratch/profile" "$identity" "$keychain" "$scratch/signed"
(umask 077 && printf '%s' "$NOTARY_KEY_BASE64" | base64 --decode > "$scratch/notary.p8")
xcrun notarytool store-credentials drover-notary --key "$scratch/notary.p8" --key-id "$NOTARY_KEY_ID" \
  --issuer "$NOTARY_ISSUER_ID" --keychain "$keychain"
rm "$scratch/notary.p8"
"$tools/notarize-catalyst.sh" "$version" "$scratch/signed/drover-macos-arm64-$version-signed.dmg" drover-notary "$3" "$keychain"
