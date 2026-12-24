#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
app=$1
sdk=$2
target=$3
out="$app/PlugIns/NotificationService.appex"
mkdir -p "$out"
python3 - "$app" "$out" "$root/../../assets/characters.json" <<'PY'
import base64, json, plistlib, sys
from pathlib import Path

app, out, portraits = map(Path, sys.argv[1:])
host = plistlib.loads((app / "Info.plist").read_bytes())
info = {k: host[k] for k in ("CFBundleVersion", "CFBundleShortVersionString", "CFBundleSupportedPlatforms",
                           "MinimumOSVersion", "UIDeviceFamily", "UIRequiredDeviceCapabilities",
                           "CFBundleDevelopmentRegion") if k in host}
info.update(CFBundleIdentifier=host["CFBundleIdentifier"] + ".NotificationService",
            CFBundleExecutable="NotificationService", CFBundlePackageType="XPC!",
            CFBundleName="NotificationService", CFBundleDisplayName="DroverHand",
            NSExtension={"NSExtensionPointIdentifier": "com.apple.usernotifications.service",
                         "NSExtensionPrincipalClass": "DroverNotificationService"})
(out / "Info.plist").write_bytes(plistlib.dumps(info))
for index, portrait in enumerate(json.loads(portraits.read_text())):
    (out / f"head-{index}.png").write_bytes(base64.b64decode(portrait["Rest"].split(",")[1], validate=True))
PY
flags=(-Xlinker -e -Xlinker _NSExtensionMain)
if [[ $sdk == iphonesimulator ]]; then
  obj=$(mktemp -d)
  trap 'rm -rf "$obj"' EXIT
  cp "$root/../Simulator.entitlements" "$obj/notification.plist"
  /usr/libexec/PlistBuddy -c 'Set :application-identifier ai.droverhand.client.dev.NotificationService' "$obj/notification.plist"
  derq query -f xml -i "$obj/notification.plist" -o "$obj/notification.der" --raw
  for item in __entitlements:plist __ents_der:der; do
    flags+=(-Xlinker -sectcreate -Xlinker __TEXT -Xlinker "${item%:*}" -Xlinker "$obj/notification.${item#*:}")
  done
fi
xcrun --sdk "$sdk" swiftc -sdk "$(xcrun --sdk "$sdk" --show-sdk-path)" -target "$target" \
  -O -parse-as-library -application-extension -module-name NotificationService \
  "${flags[@]}" "$root/Preview.swift" "$root/NotificationService.swift" \
  -o "$out/NotificationService"
