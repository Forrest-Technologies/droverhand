#!/usr/bin/env bash
set -euo pipefail

app=${1:?iOS app path is required}
if [[ ! -s "$app/Assets.car" || ! -s "$app/PrivacyInfo.xcprivacy" ]]; then
  echo '::error::The iOS app is missing its compiled assets or privacy manifest.'
  exit 1
fi

info="$app/Info.plist"
plist=/usr/libexec/PlistBuddy
storyboard=$("$plist" -c 'Print :UILaunchStoryboardName' "$info")
if [[ ! -d "$app/$storyboard.storyboardc" ]] || ! "$plist" -c 'Print :CFBundleIcons:CFBundlePrimaryIcon:CFBundleIconName' "$info"; then
  echo '::error::The iOS app is missing its launch storyboard or primary app icon.'
  exit 1
fi
