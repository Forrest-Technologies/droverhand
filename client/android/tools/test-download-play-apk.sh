#!/usr/bin/env bash
# Exercise the downloader without a Play account or Android SDK.
set -euo pipefail
script=$(realpath "$(dirname "$0")/download-play-apk.sh")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export ANDROID_HOME="$work" VERSION_CODE=18 PLAY_ACCESS_TOKEN=fixture
export digest
digest=$(printf 'ab%.0s' {1..32})
tools=build-tools/37.0.0
mkdir -p "$tools"
cat > "$tools/apksigner" <<'EOF'
#!/bin/bash
echo "Signer #1 certificate SHA-256 digest: ${signer:-$digest}"
EOF
cat > "$tools/aapt2" <<'EOF'
#!/bin/bash
echo "package: name='ai.droverhand.client' versionCode='${code:-18}' versionName='preview'"
EOF
chmod +x "$tools/"*
curl() {
  local url=${!#}
  case "$url" in
    */ai.droverhand.client/generatedApks/18)
      if [[ ! -f seen ]]; then
        touch seen
        echo '{}'
      else
        echo '{"generatedApks":[{"certificateSha256Hash":"'"$digest"'","generatedUniversalApk":{"downloadId":"one/two"}}]}'
      fi ;;
    */generatedApks/18/downloads/one%2Ftwo:download?alt=media) echo fixture ;;
    *) exit 1 ;;
  esac
}
sleep() { :; }
export -f curl sleep
bash "$script"
(cd play-apk && sha256sum --check droverhand-play-18.apk.sha256)
mv play-apk success
if code=17 bash "$script" > rejection.log; then exit 1; fi
grep -q "Unexpected APK package or version" rejection.log
mv play-apk wrong-version
if signer=$(printf 'cd%.0s' {1..32}) bash "$script" > rejection.log; then exit 1; fi
grep -q "APK signer does not match" rejection.log
[[ ! -e play-apk/droverhand-play-18.apk.sha256 ]]
