#!/usr/bin/env bash
# Require the three Android APKs of one release and their checksums, and nothing else.
# Each APK must also match the SHA-256 reported by the job that verified or signed it.
# Usage: check-release-assets.sh <directory> <version code> <direct sha256> <play sha256> <companion sha256>
set -euo pipefail

fail() {
  echo "::error::$*"
  exit 1
}

[[ $# -eq 5 ]] || fail "usage: check-release-assets.sh <directory> <version code> <direct sha256> <play sha256> <companion sha256>"
directory=$1
code=$2
trusted=("$3" "$4" "$5")
for digest in "${trusted[@]}"; do
  [[ $digest =~ ^[0-9a-f]{64}$ ]] || fail "Each expected digest must be 64 lowercase hex digits."
done
[[ $code =~ ^[1-9][0-9]*$ ]] || fail "The version code must be a positive whole number."
[[ -d $directory ]] || fail "The release asset directory was not found."
cd "$directory"

apks=("droverhand-direct-$code.apk" "droverhand-play-$code.apk" droverhand-companion.apk)
for apk in "${apks[@]}"; do
  for file in "$apk" "$apk.sha256"; do
    [[ -f $file && ! -L $file && -s $file ]] || fail "Release asset $file is missing or empty."
  done
done

expected=$(printf '%s\n' "${apks[@]}" "${apks[@]/%/.sha256}" | LC_ALL=C sort)
actual=$(find . -mindepth 1 | sed 's|^\./||' | LC_ALL=C sort)
[[ $actual == "$expected" ]] || fail "The release asset directory holds a file that is not one of the six assets."

# Each checksum file must name its own APK, so one good APK cannot vouch for another.
for index in "${!apks[@]}"; do
  apk=${apks[$index]}
  [[ $(wc -l < "$apk.sha256") -eq 1 ]] || fail "$apk.sha256 must hold exactly one line."
  read -r digest name < "$apk.sha256"
  [[ $digest =~ ^[0-9a-f]{64}$ && ${name#\*} == "$apk" ]] || fail "$apk.sha256 does not name $apk."
  sha256sum --check --strict "$apk.sha256" >/dev/null || fail "$apk does not match its checksum."
  read -r actual _ < <(sha256sum "$apk")
  [[ $actual == "${trusted[$index]}" ]] || fail "$apk is not the file that its build job produced."
done
echo "All three Android APKs match their checksums."
