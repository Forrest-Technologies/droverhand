#!/bin/bash
# Build the local simulator extension and its app-side ActivityKit controller together.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app=$1
obj=$2
widget="$app/PlugIns/RunWidget.appex"

python3 - "$here" "$app" "$widget" <<'PY'
from pathlib import Path
import plistlib
import sys

source, app, widget = (Path(path) / "Info.plist" for path in sys.argv[1:])
host = plistlib.loads(app.read_bytes())
if host["CFBundleSupportedPlatforms"] != ["iPhoneSimulator"]:
    raise SystemExit("RunWidget requires a simulator host")
info = plistlib.loads(source.read_bytes())
for key in ("CFBundleVersion", "CFBundleShortVersionString", "MinimumOSVersion",
            "CFBundleSupportedPlatforms", "UIDeviceFamily", "CFBundleDevelopmentRegion"):
    info[key] = host[key]
info["CFBundleIdentifier"] = host["CFBundleIdentifier"] + ".RunWidget"
widget.parent.mkdir(parents=True, exist_ok=True)
widget.write_bytes(plistlib.dumps(info))
host["NSSupportsLiveActivities"] = True
app.write_bytes(plistlib.dumps(host))
PY

swift=(xcrun --sdk iphonesimulator swiftc -sdk "$(xcrun --sdk iphonesimulator --show-sdk-path)"
       -target arm64-apple-ios17.0-simulator -parse-as-library -O -warnings-as-errors
       "$here/RunPhase.swift")
"${swift[@]}" -module-name DroverRun -whole-module-optimization -emit-object \
  -emit-module-path "$obj/DroverRun.swiftmodule" -emit-objc-header-path "$obj/DroverRun-Swift.h" \
  "$here/RunStatus.swift" "$here/RunActivity.swift" -o "$obj/DroverRun.o"
"${swift[@]}" -module-name RunWidget -application-extension \
  "$here/RunView.swift" "$here/RunWidget.swift" -o "$widget/RunWidget"
