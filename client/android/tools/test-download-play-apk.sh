#!/usr/bin/env bash
# Exercise the downloader without a Play account or Android SDK.
set -euo pipefail
script=$(realpath "$(dirname "$0")/download-play-apk.sh")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export ANDROID_HOME="$work" VERSION_CODE=18 PLAY_ACCESS_TOKEN=fixture
tools=build-tools/37.0.0
mkdir -p "$tools"
cat > "$tools/apksigner" <<'EOF'
#!/bin/bash
echo "V3.2 Hybrid Classical Signer: (minSdkVersion=37, maxSdkVersion=2147483647) certificate SHA-256 digest: 299480b09b54fc56742c1e309fcb4c49c1628e20a6557c5d5d9e3db9609e922b"
echo "V3.2 Hybrid PQC Signer: (minSdkVersion=37, maxSdkVersion=2147483647) certificate SHA-256 digest: c81088a4bcdc3ae98b91e81b911fdec2129ee63076aaa574cf8252630da0e26d"
echo "V3.0 Signer: certificate SHA-256 digest: ${signer:-c39f7684781c9615e231d98b817061f09b35348e6be6f5a49e51473a97b3aa5b}"
echo "Source Stamp Signer: certificate SHA-256 digest: 3257d599a49d2c961a471ca9843f59d341a405884583fc087df4237b733bbd6d"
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
        echo '{"generatedApks":[{"generatedUniversalApk":{"downloadId":"one/two"}}]}'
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
