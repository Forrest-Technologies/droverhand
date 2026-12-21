#!/bin/bash
# Offline host checks, plus compilation for both iOS SDKs. No app launch or signing.
set -euo pipefail
cd "$(dirname "$0")"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
xcrun --sdk macosx swiftc -warnings-as-errors -parse-as-library \
  RunPhase.swift RunStatus.swift RunView.swift tests/RunStatusCheck.swift -o "$out/check"
"$out/check"

check_target() {
  local sdk=$1 target=$2
  local swift=(xcrun --sdk "$sdk" swiftc -warnings-as-errors -sdk "$(xcrun --sdk "$sdk" --show-sdk-path)"
               -target "$target" -parse-as-library -typecheck RunPhase.swift)
  "${swift[@]}" RunActivity.swift RunStatus.swift
  "${swift[@]}" -application-extension RunView.swift RunWidget.swift
}

check_target iphoneos arm64-apple-ios17.0
check_target iphonesimulator arm64-apple-ios17.0-simulator
