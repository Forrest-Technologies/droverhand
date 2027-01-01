#!/usr/bin/env bash
# Exercise the release asset check with fixture files.
set -euo pipefail
script=$(realpath "$(dirname "$0")/check-release-assets.sh")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

files() {
  rm -rf assets
  mkdir assets
  local apk
  for apk in droverhand-direct-18.apk droverhand-play-18.apk droverhand-companion.apk; do
    echo "$apk fixture" > "assets/$apk"
    (cd assets && sha256sum "$apk" > "$apk.sha256")
  done
}

digest() {
  read -r value _ < <(sha256sum "assets/$1")
  echo "$value"
}

# Fresh fixture files, and the digests that their build jobs would report.
fixture() {
  files
  direct=$(digest droverhand-direct-18.apk)
  play=$(digest droverhand-play-18.apk)
  companion=$(digest droverhand-companion.apk)
}

rejected() {
  if bash "$script" assets "${2:-18}" "$direct" "$play" "$companion" > rejection.log 2>&1; then
    echo "The check accepted: $1" >&2
    exit 1
  fi
  grep -q "$1" rejection.log
}

fixture
bash "$script" assets 18 "$direct" "$play" "$companion" | grep -q "All three Android APKs match"

fixture
rm assets/droverhand-companion.apk
rejected "droverhand-companion.apk is missing"

fixture
rm assets/droverhand-direct-18.apk assets/droverhand-direct-18.apk.sha256
rejected "droverhand-direct-18.apk is missing"

fixture
rm assets/droverhand-play-18.apk.sha256
rejected "droverhand-play-18.apk.sha256 is missing"

fixture
echo tampered >> assets/droverhand-play-18.apk
rejected "droverhand-play-18.apk does not match its checksum"

fixture
printf '%064d  droverhand-direct-18.apk\n' 0 > assets/droverhand-direct-18.apk.sha256
rejected "droverhand-direct-18.apk does not match its checksum"

# A checksum that is valid for another APK must not vouch for this one.
fixture
cp assets/droverhand-play-18.apk.sha256 assets/droverhand-companion.apk.sha256
rejected "droverhand-companion.apk.sha256 does not name droverhand-companion.apk"

fixture
cat assets/droverhand-play-18.apk.sha256 >> assets/droverhand-companion.apk.sha256
rejected "must hold exactly one line"

# A swapped APK with a checksum file that agrees with it is still not the file that was built.
fixture
echo "another companion" > assets/droverhand-companion.apk
(cd assets && sha256sum droverhand-companion.apk > droverhand-companion.apk.sha256)
rejected "droverhand-companion.apk is not the file that its build job produced"
fixture
echo "another direct" > assets/droverhand-direct-18.apk
(cd assets && sha256sum droverhand-direct-18.apk > droverhand-direct-18.apk.sha256)
rejected "droverhand-direct-18.apk is not the file that its build job produced"

# The expected digests are positional: two of them swapped must fail.
fixture
swapped=$direct direct=$play play=$swapped
rejected "is not the file that its build job produced"

fixture
play=$(tr '[:lower:]' '[:upper:]' <<< "$play")
rejected "64 lowercase hex digits"
fixture
companion=
rejected "64 lowercase hex digits"
fixture
direct=${direct:1}
rejected "64 lowercase hex digits"
fixture
if bash "$script" assets 18 "$direct" "$play" > rejection.log 2>&1; then exit 1; fi
grep -q "usage:" rejection.log

fixture
echo bundle > assets/app-release.aab
rejected "not one of the six assets"

fixture
mkdir assets/extra
rejected "not one of the six assets"

# Assets of another build are both missing and extra.
fixture
rejected "droverhand-direct-19.apk is missing" 19
rejected "positive whole number" 0
echo "Release asset check tests passed."
