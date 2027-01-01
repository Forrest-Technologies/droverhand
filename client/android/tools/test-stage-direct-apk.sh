#!/usr/bin/env bash
# Exercise the direct APK staging with throwaway keys and no Android SDK. The apksigner
# stand-in reads the real certificate of each signed fixture, so the comparison is real.
set -euo pipefail
script=$(realpath "$(dirname "$0")/stage-direct-apk.sh")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export ANDROID_HOME="$work" VERSION_CODE=18
tools=build-tools/37.0.0
mkdir -p "$tools"
cat > "$tools/apksigner" <<'STUB'
#!/bin/bash
[[ $1 == verify && $2 == --print-certs ]] || exit 2
digest=$(keytool -printcert -jarfile "$3" | awk '/SHA256:/ { gsub(":", "", $NF); print tolower($NF) }' | sort -u)
[[ -n $digest ]] || exit 1
echo "Signer #1 certificate DN: CN=Direct APK Test"
echo "Signer #1 certificate SHA-256 digest: $digest"
echo "Signer #1 certificate SHA-1 digest: 0000000000000000000000000000000000000000"
if [[ -n ${stamp:-} ]]; then
  echo "Source Stamp Signer: certificate SHA-256 digest: $stamp"
fi
STUB
chmod +x "$tools/apksigner"

# Prints the certificate SHA-256 of a new throwaway key and signs a fixture APK with it.
signed_fixture() {
  keytool -genkeypair -keystore "$1.p12" -storetype PKCS12 -alias direct-test \
    -storepass testpass -keypass testpass -dname "CN=Direct APK Test $1" \
    -keyalg RSA -keysize 2048 -validity 2 >/dev/null 2>&1
  echo "$1 fixture" > "$1.txt"
  jar --create --file "$1.apk" "$1.txt"
  jarsigner -keystore "$1.p12" -storetype PKCS12 -storepass testpass "$1.apk" direct-test >/dev/null 2>&1
  keytool -list -v -keystore "$1.p12" -storepass testpass -alias direct-test 2>/dev/null |
    awk '/SHA256:/ { gsub(":", "", $NF); print tolower($NF) }' | head -n 1
}

rejected() {
  if bash "$script" "${2:-upload.apk}" > rejection.log 2>&1; then
    echo "The staging accepted: $1" >&2
    exit 1
  fi
  grep -q "$1" rejection.log
  [[ ! -e direct-apk ]]
}

upload=$(signed_fixture upload)
other=$(signed_fixture other)
[[ $upload =~ ^[0-9a-f]{64}$ && $other =~ ^[0-9a-f]{64}$ && $upload != "$other" ]]

# The expected fingerprint may be upper case, as Play Console shows it.
ANDROID_PLAY_UPLOAD_CERT_SHA256=$(tr '[:lower:]' '[:upper:]' <<< "$upload") bash "$script" upload.apk > staged.log
cmp upload.apk direct-apk/droverhand-direct-18.apk
(cd direct-apk && sha256sum --check droverhand-direct-18.apk.sha256)
[[ $(find direct-apk -type f | wc -l) -eq 2 ]]
if grep -q "$upload" staged.log; then exit 1; fi
rm -r direct-apk

export ANDROID_PLAY_UPLOAD_CERT_SHA256=$upload
# An APK signed with any other key is refused, and so is the wrong expected certificate.
rejected "Direct APK signer does not match" other.apk
ANDROID_PLAY_UPLOAD_CERT_SHA256=$other rejected "Direct APK signer does not match"
ANDROID_PLAY_UPLOAD_CERT_SHA256=$(printf 'cd%.0s' {1..32}) rejected "Direct APK signer does not match"
# A store stamp is ignored. An unsigned file, a missing file and a bad variable are refused.
stamp=$other bash "$script" upload.apk
rm -r direct-apk
jar --create --file unsigned.apk upload.txt
if bash "$script" unsigned.apk > rejection.log 2>&1; then exit 1; fi
[[ ! -e direct-apk ]]
rejected "release APK was not found" absent.apk
ANDROID_PLAY_UPLOAD_CERT_SHA256=abc rejected "Set ANDROID_PLAY_UPLOAD_CERT_SHA256"
if VERSION_CODE=0 bash "$script" upload.apk > rejection.log 2>&1; then exit 1; fi
[[ ! -e direct-apk ]]
echo "Direct APK staging tests passed."
