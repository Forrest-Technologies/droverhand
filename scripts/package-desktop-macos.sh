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
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp -R "$publish_dir"/. "$app/Contents/MacOS/"
chmod 0755 "$app/Contents/MacOS/Drover.Native"

# codesign reads a folder whose name has a dot (Uno.Fonts.OpenSans) as a nested bundle and refuses the app.
# Keep such folders in Resources and leave a link, so the runtime still finds them next to the executable.
for folder in "$app"/Contents/MacOS/*.*/; do
  if [[ -d "$folder" && ! -L "${folder%/}" ]]; then
    name=$(basename "$folder")
    mv "${folder%/}" "$app/Contents/Resources/$name"
    ln -s "../Resources/$name" "$app/Contents/MacOS/$name"
  fi
done
install -m 0644 src/Shared/Web/icon-512.png "$app/Contents/Resources/drover.png"

cat > "$app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDisplayName</key><string>DroverHand</string>
  <key>CFBundleExecutable</key><string>Drover.Native</string>
  <key>CFBundleIconFile</key><string>drover.png</string>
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

  while IFS= read -r -d '' file; do
    if [[ "$file" != "$app/Contents/MacOS/Drover.Native" ]] && file -b "$file" | grep -q 'Mach-O'; then
      codesign --force --options runtime --timestamp --sign "$signing_identity" "$file"
    fi
  done < <(find "$app/Contents/MacOS" -type f -print0)
  codesign --force --options runtime --timestamp --entitlements "$entitlements" --sign "$signing_identity" "$app"
  codesign --display --entitlements - "$app" > "$temp/signed-entitlements.plist"
  [[ "$(/usr/libexec/PlistBuddy -c 'Print :com.apple.security.cs.allow-jit' "$temp/signed-entitlements.plist")" == true ]]
  codesign --verify --deep --strict --verbose=2 "$app"
else
  # Apple silicon refuses an app whose signature is missing or no longer matches its files, and says it is
  # damaged. An ad-hoc signature fixes that. It is not an identity, so the first open still asks for approval.
  # Sign every file, then the app. --deep reads the folders inside Contents/MacOS as nested bundles and fails,
  # and --strict wants each loose .dll signed as code.
  while IFS= read -r -d '' file; do
    if [[ "$file" != "$app/Contents/MacOS/Drover.Native" ]]; then
      codesign --force --sign - "$file"
    fi
  done < <(find "$app/Contents/MacOS" -type f -print0)
  codesign --force --sign - "$app"
  codesign --verify --strict --verbose=2 "$app"
fi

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
