#!/bin/bash
# Build the DroverRunStatus controller and, on iOS, the RunWidget extension.
# Usage: build.sh <app> <obj> <sdkname> <target>
# Simulator always packages the widget. Device and TestFlight packaging call this
# only after a separate RunWidget profile has been validated. Catalyst builds the
# local notice controller and never packages a widget.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app=$1
obj=$2
sdkname=$3
target=$4
widget="$app/PlugIns/RunWidget.appex"

python3 - "$here" "$app" "$widget" "$sdkname" <<'PY'
from pathlib import Path
import plistlib
import sys

source, app, widget, sdkname = sys.argv[1:]
info_path = Path(app) / "Info.plist"
if (Path(app) / "Contents" / "Info.plist").is_file():
    info_path = Path(app) / "Contents" / "Info.plist"
host = plistlib.loads(info_path.read_bytes())
platforms = host.get("CFBundleSupportedPlatforms") or []
catalyst = sdkname == "macosx" or "MacOSX" in platforms or (Path(app) / "Contents").is_dir()
if catalyst:
    if Path(widget).exists() or "NSSupportsLiveActivities" in host:
        raise SystemExit("Mac Catalyst must not package RunWidget")
    raise SystemExit(0)
if sdkname not in {"iphonesimulator", "iphoneos"}:
    raise SystemExit("RunWidget requires an iOS host")
expected = "iPhoneSimulator" if sdkname == "iphonesimulator" else "iPhoneOS"
if platforms != [expected]:
    raise SystemExit(f"RunWidget host must target {expected}")
info = plistlib.loads((Path(source) / "Info.plist").read_bytes())
for key in ("CFBundleVersion", "CFBundleShortVersionString", "MinimumOSVersion",
            "CFBundleSupportedPlatforms", "UIDeviceFamily", "CFBundleDevelopmentRegion"):
    info[key] = host[key]
info["CFBundleIdentifier"] = host["CFBundleIdentifier"] + ".RunWidget"
widget_dir = Path(widget)
widget_dir.mkdir(parents=True, exist_ok=True)
(widget_dir / "Info.plist").write_bytes(plistlib.dumps(info))
host["NSSupportsLiveActivities"] = True
info_path.write_bytes(plistlib.dumps(host))
PY

if [[ $sdkname == macosx ]]; then
  sysroot=$(xcrun --sdk macosx --show-sdk-path)
  xcrun --sdk macosx swiftc -sdk "$sysroot" \
    -target "$target" -parse-as-library -O -warnings-as-errors \
    -F "$sysroot/System/iOSSupport/System/Library/Frameworks" \
    -module-name DroverRun -whole-module-optimization -emit-object \
    -emit-module-path "$obj/DroverRun.swiftmodule" -emit-objc-header-path "$obj/DroverRun-Swift.h" \
    "$here/RunPhase.swift" "$here/RunStatus.swift" "$here/RunNotice.swift" -o "$obj/DroverRun.o"
  exit 0
fi

swift=(xcrun --sdk "$sdkname" swiftc -sdk "$(xcrun --sdk "$sdkname" --show-sdk-path)"
       -target "$target" -parse-as-library -O -warnings-as-errors
       "$here/RunPhase.swift")
"${swift[@]}" -module-name DroverRun -whole-module-optimization -emit-object \
  -emit-module-path "$obj/DroverRun.swiftmodule" -emit-objc-header-path "$obj/DroverRun-Swift.h" \
  "$here/RunStatus.swift" "$here/RunActivity.swift" -o "$obj/DroverRun.o"
"${swift[@]}" -module-name RunWidget -application-extension \
  "$here/RunView.swift" "$here/RunWidget.swift" -o "$widget/RunWidget"
