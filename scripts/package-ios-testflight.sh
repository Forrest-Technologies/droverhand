#!/usr/bin/env bash
set -euo pipefail

version=${1:?marketing version is required}
build=${2:?build number is required}
umask 077
temp=$(mktemp -d)
keychain="$temp/drover-ios.keychain-db"
profile=
original_keychains=()
while IFS= read -r entry; do
  entry=${entry#*\"}
  original_keychains+=("${entry%\"*}")
done < <(security list-keychains -d user)

cleanup() {
  security list-keychains -d user -s "${original_keychains[@]}" >/dev/null 2>&1 || true
  security delete-keychain "$keychain" >/dev/null 2>&1 || true
  if [[ -n "$profile" ]]; then
    rm -f "$profile"
  fi
  rm -rf "$temp"
}
trap cleanup EXIT

printf '%s' "$IOS_CERTIFICATE_BASE64" | base64 --decode > "$temp/cert.p12"
printf '%s' "$IOS_PROFILE_BASE64" | base64 --decode > "$temp/profile.mobileprovision"
security cms -D -i "$temp/profile.mobileprovision" > "$temp/profile.plist"
uuid=$(/usr/libexec/PlistBuddy -c 'Print :UUID' "$temp/profile.plist")
[[ "$uuid" =~ ^[A-Fa-f0-9-]{36}$ ]]
profiles="$HOME/Library/MobileDevice/Provisioning Profiles"
mkdir -p "$profiles"
if [[ -e "$profiles/$uuid.mobileprovision" ]]; then
  echo '::error::A profile with the supplied UUID is already installed.'
  exit 1
fi
profile="$profiles/$uuid.mobileprovision"
cp "$temp/profile.mobileprovision" "$profile"

password=$(openssl rand -hex 24)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security import "$temp/cert.p12" -k "$keychain" -P "$IOS_CERTIFICATE_PASSWORD" -T /usr/bin/codesign
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain"
security list-keychains -d user -s "$keychain" "${original_keychains[@]}"
identity=$(security find-identity -v -p codesigning "$keychain" | awk '/"Apple Distribution: / && !found { print $2; found=1 }')
if [[ -z "$identity" ]]; then
  echo '::error::The iOS certificate has no Apple Distribution identity.'
  exit 1
fi
unset IOS_CERTIFICATE_BASE64 IOS_CERTIFICATE_PASSWORD IOS_PROFILE_BASE64

mkdir -p artifacts/testflight
ipa="drover-ios-$version-$build.ipa"
dotnet publish src/Drover.Native -f net11.0-ios -c Release -warnaserror \
  -p:DroverNativeTargetFrameworks=net11.0-ios -p:DroverEnableApple=true \
  -p:RuntimeIdentifier=ios-arm64 -p:BuildIpa=true \
  "-p:CodesignKey=$identity" "-p:CodesignProvision=$uuid" \
  -p:CodesignEntitlements=Platforms/iOS/Entitlements.plist \
  "-p:ApplicationDisplayVersion=$version" "-p:ApplicationVersion=$build" \
  "-p:IpaPackagePath=$PWD/artifacts/testflight/$ipa"
(
  cd artifacts/testflight
  shasum -a 256 "$ipa" > "$ipa.sha256"
)
