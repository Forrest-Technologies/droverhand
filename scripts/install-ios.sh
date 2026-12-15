#!/bin/zsh
set -e

CODESIGN_KEY='Apple Development: Brian Lehmann (GTT6J95U63)'
PROFILE_UUID='ecf7b4e1-018d-4f8c-ae3e-3c2a7f6d0063'
DEVICE_UDID_OR_NAME='00008160-0002190A0E50000A'

dotnet build src/Drover.Native -f net11.0-ios -c Debug \
  -p:DroverNativeTargetFrameworks=net11.0-ios \
  -p:DroverEnableApple=true \
  -p:RuntimeIdentifier=ios-arm64 \
  -p:UseInterpreter=false \
  -p:CodesignKey="$CODESIGN_KEY" \
  -p:CodesignProvision="$PROFILE_UUID" \
  -p:CodesignEntitlements=Platforms/iOS/Entitlements.plist

xcrun devicectl device install app --device "$DEVICE_UDID_OR_NAME" \
  'src/Drover.Native/bin/Debug/net11.0-ios/ios-arm64/Drover.Native.app'
