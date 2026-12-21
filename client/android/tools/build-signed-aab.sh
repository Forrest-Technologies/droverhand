#!/usr/bin/env bash
# Builds, signs and verifies the push-enabled release app bundle for ai.droverhand.client.
#
# The Play internal testing workflow and local builders both run this script, so the
# Gradle task, the push configuration check and the signing certificate check cannot
# drift. It stops at a verified signed bundle. Uploading to Play is CI only, and only
# after tools/preflight-distribution.py passes. A bundle from this script is for testing
# the build. It is not approved for distribution. The release APK is built with it because
# the preflight compares the two packages.
#
# Inputs come from environment variables or gitignored files. Nothing is read from
# arguments, and no value is printed.
#
#   Push (all five, see push.properties.example):
#     DROVER_ANDROID_PUSH_EXPO_PROJECT_ID, DROVER_ANDROID_PUSH_FIREBASE_APP_ID,
#     DROVER_ANDROID_PUSH_FIREBASE_API_KEY, DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID,
#     DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID        (or client/android/push.properties)
#
#   Upload signing (see play-signing.properties.example):
#     ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64 or ANDROID_PLAY_UPLOAD_KEYSTORE_FILE
#     ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD
#     ANDROID_PLAY_UPLOAD_KEY_ALIAS                 (default droverhand-play-upload)
#     ANDROID_PLAY_UPLOAD_CERT_SHA256               (or client/android/play-signing.properties)
#
#   Version:
#     DROVER_ANDROID_VERSION_CODE   positive integer, must rise with every Play upload
#     DROVER_ANDROID_VERSION_NAME   optional, default 0.1.0-internal.<code>
#
# Windows: run from Git Bash with JAVA_HOME set to a JDK 17 or newer.
set -euo pipefail
export LC_ALL=C

readonly DEFAULT_KEY_ALIAS="droverhand-play-upload"

android_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
signing_file="$android_dir/play-signing.properties"
aab="$android_dir/app/build/outputs/bundle/release/app-release.aab"

fail() {
  echo "build-signed-aab: $*" >&2
  exit 1
}

# Value of a key in a simple key=value file, or nothing. Never sourced or evaluated.
file_value() {
  [[ -f "$2" ]] || return 0
  local line
  line=$(grep -E "^[[:space:]]*$1[[:space:]]*[=:]" "$2" | tail -n 1 || true)
  line=${line#*[=:]}
  line=${line%$'\r'}
  line="${line#"${line%%[![:space:]]*}"}"
  printf '%s' "${line%"${line##*[![:space:]]}"}"
}

native_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi
}

# A Windows Store shim named python3 exists but does not run, so each candidate must work.
python_bin=""
for candidate in "${PYTHON_BINARY:-}" python3 python; do
  if [[ -n "$candidate" ]] && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
    python_bin=$candidate
    break
  fi
done
[[ -n "$python_bin" ]] || fail "Python 3.9 or newer was not found. Install it or set PYTHON_BINARY."
export PYTHON_BINARY="$python_bin"

java_bin_dir=""
[[ -n "${JAVA_HOME:-}" ]] && java_bin_dir="$JAVA_HOME/bin/"
command -v "${java_bin_dir}keytool" >/dev/null 2>&1 || fail "keytool was not found. Set JAVA_HOME to a JDK."
command -v "${java_bin_dir}jarsigner" >/dev/null 2>&1 || fail "jarsigner was not found. Set JAVA_HOME to a JDK."
keytool_bin="${java_bin_dir}keytool"
jarsigner_bin="${java_bin_dir}jarsigner"

# Version.
version_code=${DROVER_ANDROID_VERSION_CODE:-}
[[ "$version_code" =~ ^[1-9][0-9]{0,8}$ ]] || fail "Set DROVER_ANDROID_VERSION_CODE to a positive integer."
version_name=${DROVER_ANDROID_VERSION_NAME:-0.1.0-internal.$version_code}
[[ "$version_name" =~ ^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$ ]] || fail "DROVER_ANDROID_VERSION_NAME has an unsupported shape."

# Push must be complete. The rules live in android_push_config.py, the same tool Gradle runs.
"$python_bin" "$android_dir/tools/android_push_config.py" --require-configured >/dev/null

# Signing inputs.
keystore_password=${ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD:-$(file_value keystorePassword "$signing_file")}
key_alias=${ANDROID_PLAY_UPLOAD_KEY_ALIAS:-$(file_value keyAlias "$signing_file")}
key_alias=${key_alias:-$DEFAULT_KEY_ALIAS}
cert_sha256=${ANDROID_PLAY_UPLOAD_CERT_SHA256:-$(file_value certSha256 "$signing_file")}
keystore_file=${ANDROID_PLAY_UPLOAD_KEYSTORE_FILE:-$(file_value keystoreFile "$signing_file")}
[[ -n "$keystore_password" ]] || fail "Set ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD or keystorePassword in play-signing.properties."
[[ "$cert_sha256" =~ ^[[:xdigit:]]{64}$ ]] || fail "Set ANDROID_PLAY_UPLOAD_CERT_SHA256 to the 64 hex digit upload certificate SHA-256."
expected_sha256=$(printf '%s' "$cert_sha256" | tr '[:upper:]' '[:lower:]')

work_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/drover-aab.XXXXXX")
trap 'rm -rf "$work_dir"' EXIT
umask 077

if [[ -n "${ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64:-}" ]]; then
  keystore_file="$work_dir/upload.p12"
  printf '%s' "$ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64" | base64 --decode > "$keystore_file"
elif [[ -n "$keystore_file" ]]; then
  [[ "$keystore_file" = /* || "$keystore_file" =~ ^[A-Za-z]:[/\\] ]] || keystore_file="$android_dir/$keystore_file"
  [[ -f "$keystore_file" ]] || fail "The upload keystore file was not found."
else
  fail "Set ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64 or ANDROID_PLAY_UPLOAD_KEYSTORE_FILE (or keystoreFile in play-signing.properties)."
fi
keystore_native=$(native_path "$keystore_file")

# Prints the lowercase SHA-256 fingerprints of the signing certificate, one per line.
fingerprints() {
  awk '/SHA256:/ { gsub(":", "", $NF); print tolower($NF) }' | sort -u
}

export STORE_PASSWORD="$keystore_password"
actual=$("$keytool_bin" -list -v -keystore "$keystore_native" -storetype PKCS12 \
  -storepass:env STORE_PASSWORD -alias "$key_alias" 2>/dev/null | fingerprints) \
  || fail "The upload keystore could not be opened with that password and key alias."
[[ "$actual" == "$expected_sha256" ]] || fail "The upload key certificate does not match ANDROID_PLAY_UPLOAD_CERT_SHA256."

echo "Building ai.droverhand.client $version_name ($version_code) with push configured."
(
  cd "$android_dir"
  export DROVER_UPLOAD_STORE_FILE="$keystore_native"
  export DROVER_UPLOAD_STORE_PASSWORD="$keystore_password"
  export DROVER_UPLOAD_KEY_PASSWORD="$keystore_password"
  export DROVER_UPLOAD_KEY_ALIAS="$key_alias"
  export DROVER_UPLOAD_STORE_TYPE=PKCS12
  build=(./gradlew --no-daemon :app:bundleRelease :app:assembleRelease
    "-Pdrover.versionCode=$version_code" "-Pdrover.versionName=$version_name")
  # Gradle stops resolving the entire repository after a 429. Retry only this build,
  # before any distribution checks or Play authentication, using the same versions.
  if ! "${build[@]}" 2>&1 | tee "$work_dir/gradle.log"; then
    statuses=("${PIPESTATUS[@]}")
    if (( statuses[1] != 0 )); then
      exit "${statuses[1]}"
    fi
    if ! grep -Eq "Could not (GET|HEAD) 'https://repo[.]maven[.]apache[.]org/maven2/[^']+'[.] Received status code 429( |$)" "$work_dir/gradle.log"; then
      exit "${statuses[0]}"
    fi
    echo "Maven Central rate limited this build. Retrying once with Google's Maven Central mirror."
    "${build[@]}" -Pdrover.centralMirror=true --max-workers=2
  fi
)

# Verify the bundle: release shape, push in BuildConfig, signed, SBOM, then the certificate.
"$python_bin" "$android_dir/tools/verify-release.py" "$aab" \
  --app-build "$android_dir/app/build" \
  --require-signed \
  --require-push \
  --version-code "$version_code" \
  --version-name "$version_name" \
  --sbom "$android_dir/app/build/outputs/sbom/drover-android-$version_name-$version_code.cdx.json"

"$jarsigner_bin" -verify -strict -keystore "$keystore_native" -storetype PKCS12 \
  -storepass:env STORE_PASSWORD "$(native_path "$aab")" "$key_alias" >/dev/null \
  || fail "The bundle signature did not verify."
signed=$("$keytool_bin" -printcert -jarfile "$(native_path "$aab")" | fingerprints)
[[ "$signed" == "$expected_sha256" ]] || fail "The bundle certificate does not match ANDROID_PLAY_UPLOAD_CERT_SHA256."

echo "Verified signed bundle: $aab"
echo "certificateSha256Matches=true"
echo "Not approved for distribution. tools/preflight-distribution.py must pass before any upload."
