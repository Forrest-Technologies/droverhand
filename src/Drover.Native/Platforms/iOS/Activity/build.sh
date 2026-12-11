#!/bin/bash
set -euo pipefail
output=$1
rid=$2
version=$3
build=$4
profile=$5
source_dir=$(dirname "$0")
# The iOS manifest owns the host id, even when the checks build overrides ApplicationId.
bundle=$(plutil -extract CFBundleIdentifier raw -o - "$source_dir/../Info.plist")
sdk=iphoneos
suffix=
arch=arm64
if [[ $rid == iossimulator-* ]]; then
    sdk=iphonesimulator
    suffix=-simulator
    if [[ $rid == iossimulator-x64 ]]; then arch=x86_64; fi
fi

framework="$output/DroverStatus.framework"
widget="$output/RunWidget.appex"
mkdir -p "$framework" "$widget"
compile() {
    local minimum=$1
    shift
    xcrun --sdk "$sdk" swiftc -sdk "$(xcrun --sdk "$sdk" --show-sdk-path)" \
        -target "$arch-apple-ios$minimum$suffix" -O -parse-as-library "$source_dir/Run.swift" "$@"
}
compile 15.0 -emit-library -module-name DroverStatus "$source_dir/Bridge.swift" \
    -Xlinker -install_name -Xlinker @rpath/DroverStatus.framework/DroverStatus -o "$framework/DroverStatus"
compile 16.2 -application-extension -module-name RunWidget "$source_dir/Widget.swift" \
    -o "$widget/RunWidget"

write_info() {
    local info="$1/Info.plist"
    plutil -create xml1 "$info"
    plutil -insert CFBundleIdentifier -string "$bundle.$2" "$info"
    plutil -insert CFBundleExecutable -string "$2" "$info"
    plutil -insert CFBundleName -string "$2" "$info"
    plutil -insert CFBundlePackageType -string "$3" "$info"
    plutil -insert MinimumOSVersion -string "$4" "$info"
    plutil -insert CFBundleShortVersionString -string "$version" "$info"
    plutil -insert CFBundleVersion -string "$build" "$info"
}
write_info "$framework" DroverStatus FMWK 15.0
write_info "$widget" RunWidget 'XPC!' 16.2
plutil -insert CFBundleDisplayName -string DroverHand "$widget/Info.plist"
plutil -insert NSExtension -dictionary "$widget/Info.plist"
plutil -insert NSExtension.NSExtensionPointIdentifier -string com.apple.widgetkit-extension "$widget/Info.plist"
if [[ $sdk == iphoneos ]]; then
    cp "$profile" "$widget/embedded.mobileprovision"
    security cms -D -i "$profile" | plutil -extract Entitlements xml1 -o "$output/RunWidget.entitlements" -
fi
