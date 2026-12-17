#!/usr/bin/env bash
set -euo pipefail

publish_dir=${1:?publish directory is required}
output_dir=${2:?output directory is required}
version=${3:?version is required}
status=${4:-unsigned}
signing_identity=${5:-}

if [[ ! "$version" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)(-preview\.([0-9]+))?$ ]]; then
  echo "version must have the form 1.2.3 or 1.2.3-preview.1" >&2
  exit 1
fi
major=${BASH_REMATCH[1]}
minor=${BASH_REMATCH[2]}
patch=${BASH_REMATCH[3]}
preview_revision=${BASH_REMATCH[5]:-}
revision=${preview_revision:-99999}
if [[ -n "$preview_revision" ]] && (( revision > 99998 )); then
  echo "preview number must be at most 99998" >&2
  exit 1
fi
short_version="$major.$minor.$patch"
bundle_version="$major.$minor.$((patch * 100000 + revision))"
if [[ ! -x "$publish_dir/Drover.Native" ]]; then
  echo "the publish directory does not contain the Drover.Native executable" >&2
  exit 1
fi

case "$(uname -m)" in
  arm64) architecture=arm64 ;;
  x86_64) architecture=x64 ;;
  *) echo "unsupported macOS architecture" >&2; exit 1 ;;
esac

temp=$(mktemp -d "${TMPDIR:-/tmp}/drover-macos-package.XXXXXX")
trap 'rm -r "$temp"' EXIT
app="$temp/DroverHand.app"
macos="$app/Contents/MacOS"
resources="$app/Contents/Resources"
mkdir -p "$macos" "$resources"
cp -R "$publish_dir"/. "$resources/"

# Strict verification treats files in MacOS as native code. The .NET host
# resolves the entry assembly link and looks for its runtime beside the DLL.
for item in "$resources"/*; do
  if [[ -f "$item" && "$(file -b "$item")" == *Mach-O* ]]; then
    name=${item##*/}
    mv "$item" "$macos/$name"
    ln -s "../MacOS/$name" "$item"
  fi
done
chmod 0755 "$macos/Drover.Native"
ln -s ../Resources/Drover.Native.dll "$macos/Drover.Native.dll"
# CoreCLR probes beside its resolved native library.
ln -s ../Resources/System.Private.CoreLib.dll "$macos/System.Private.CoreLib.dll"

# Uno probes Resources relative to the resolved managed assembly directory.
mkdir -p "$resources/Resources"
for asset in "$resources"/Assets* "$resources"/Uno.Fonts.* "$resources"/*.png; do
  if [[ -e "$asset" ]]; then
    ln -s "../${asset##*/}" "$resources/Resources/"
  fi
done
install -m 0644 assets/brandkit/03-platforms/macos/DroverHand.icns "$app/Contents/Resources/DroverHand.icns"

cat > "$app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDisplayName</key><string>DroverHand</string>
  <key>CFBundleExecutable</key><string>Drover.Native</string>
  <key>CFBundleIconFile</key><string>DroverHand.icns</string>
  <key>CFBundleIdentifier</key><string>com.forresttechnologies.drover.client</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>DroverHand</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$short_version</string>
  <key>CFBundleVersion</key><string>$bundle_version</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>DroverHand uses the microphone when you record a message or call a bot.</string>
</dict>
</plist>
EOF

# Sign native dependencies first. Unsigned downloads need an ad-hoc
# signature for Apple silicon, even though it does not identify a publisher.
sign=(--force --sign -)
if [[ -n "$signing_identity" ]]; then
  sign=(--force --options runtime --timestamp --sign "$signing_identity")
fi
while IFS= read -r -d '' file; do
  if [[ "$file" != "$macos/Drover.Native" ]]; then
    codesign "${sign[@]}" "$file"
  fi
done < <(find "$macos" -type f -print0)

if [[ -n "$signing_identity" ]]; then
  entitlements="$temp/entitlements.plist"
  cat > "$entitlements" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.device.audio-input</key><true/>
</dict>
</plist>
EOF

  codesign "${sign[@]}" --entitlements "$entitlements" "$app"
  codesign --display --entitlements - "$app" > "$temp/signed-entitlements.plist"
  [[ "$(/usr/libexec/PlistBuddy -c 'Print :com.apple.security.cs.allow-jit' "$temp/signed-entitlements.plist")" == true ]]
  [[ "$(/usr/libexec/PlistBuddy -c 'Print :com.apple.security.device.audio-input' "$temp/signed-entitlements.plist")" == true ]]
else
  codesign "${sign[@]}" "$app"
fi
codesign --verify --deep --strict --verbose=2 "$app"

mkdir -p "$output_dir"
dmg="$output_dir/drover-macos-$architecture-$version-$status.dmg"
# The disk image shows the app next to an Applications shortcut, so installing is a drag.
stage="$temp/dmg"
mkdir -p "$stage"
cp -R "$app" "$stage/DroverHand.app"
ln -s /Applications "$stage/Applications"
# On hosted macOS runners hdiutil create intermittently fails with "Resource busy" while the system still holds the
# staged files. Only that step is tried again, a bounded number of times; any other failure still ends the build.
for attempt in 1 2 3 4; do
  if hdiutil create -volname DroverHand -srcfolder "$stage" -ov -format UDZO "$dmg" >&2; then
    break
  fi
  if ((attempt == 4)); then
    echo "hdiutil create failed $attempt times" >&2
    exit 1
  fi
  echo "hdiutil create failed; trying again in $((attempt * 5)) s" >&2
  sleep $((attempt * 5))
done
printf '%s\n' "$dmg"
