#!/usr/bin/env bash
set -euo pipefail

ipa=${1:?IPA path is required}
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
ditto -x -k "$ipa" "$temp"
app=$(find "$temp/Payload" -maxdepth 1 -name '*.app' -type d -print -quit)
scripts/check-ios-app.sh "$app"
codesign --verify --deep --strict "$app"
codesign -d --entitlements - --xml "$app" > "$temp/signed.plist"
security cms -D -i "$app/embedded.mobileprovision" > "$temp/profile.plist"
team=$(codesign -dv "$app" 2>&1 | sed -n 's/^TeamIdentifier=//p')
python3 - "$temp" "$app" "$team" <<'PY'
from pathlib import Path
import plistlib
import sys

temp, app = map(Path, sys.argv[1:3])
team = sys.argv[3]
bundle_id = "com.forresttechnologies.drover.client"

def load(path):
    with path.open("rb") as stream:
        return plistlib.load(stream)

info = load(app / "Info.plist")
profile = load(temp / "profile.plist")
signed = load(temp / "signed.plist")
profile_entitlements = profile["Entitlements"]
prefix = profile["ApplicationIdentifierPrefix"][0]
app_id = f"{prefix}.{bundle_id}"

if (
    not team
    or info["CFBundleIdentifier"] != bundle_id
    or profile["TeamIdentifier"] != [team]
    or signed.get("com.apple.developer.team-identifier") != team
    or signed.get("application-identifier") != app_id
    or profile_entitlements.get("application-identifier") != app_id
    or profile_entitlements.get("get-task-allow")
    or "ProvisionedDevices" in profile
    or profile.get("ProvisionsAllDevices")
):
    raise SystemExit("The IPA must use the DroverHand App Store profile and its Apple Distribution team.")

allowed = {
    "application-identifier": app_id,
    "com.apple.developer.team-identifier": team,
    "keychain-access-groups": [app_id],
    "get-task-allow": False,
    "beta-reports-active": True,
}
if signed.get("keychain-access-groups") != [app_id] or any(
    key not in allowed or allowed[key] != value for key, value in signed.items()
):
    raise SystemExit("The IPA contains unexpected signing entitlements.")
PY
