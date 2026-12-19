#!/bin/bash
# Resolve the pinned React Native and Hermes Apple frameworks without copying
# them into the repository. Callers source this file.
set -euo pipefail

apple_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
client_root=$(cd "$apple_root/.." && pwd)

drover_apple_sdk() {
  if [[ -n "${DROVER_APPLE_SDK:-}" ]]; then
    printf '%s\n' "$DROVER_APPLE_SDK"
    return
  fi
  if [[ -d "$apple_root/.sdk/core" ]]; then
    printf '%s\n' "$apple_root/.sdk"
    return
  fi
  echo "Set DROVER_APPLE_SDK to a directory that already holds the pinned React Native 0.88.2 and Hermes 260318099.0.5 Apple frameworks." >&2
  echo "See client/apple/README.md. Do not commit those binaries." >&2
  return 1
}

drover_require_sdk() {
  local sdk=$1
  local missing=0
  for path in \
    "$sdk/core/React.xcframework" \
    "$sdk/core/ReactNativeHeaders.xcframework" \
    "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework" \
    "$sdk/dependencies/packages/react-native/third-party/ReactNativeDependenciesHeaders.xcframework" \
    "$sdk/hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework" \
    "$sdk/local/hermesvm.xcframework"
  do
    if [[ ! -e "$path" ]]; then
      echo "Missing pinned framework: $path" >&2
      missing=1
    fi
  done
  if [[ $missing -ne 0 ]]; then
    echo "iOS needs sdk/local/hermesvm.xcframework built without Boost.Context. Catalyst uses the stock Hermes slice." >&2
    return 1
  fi
  if [[ -f "$sdk/core.tar.gz" && -f "$sdk/dependencies.tar.gz" && -f "$sdk/hermes.tar.gz" ]]; then
    (cd "$sdk" && shasum -a 256 -c "$apple_root/frameworks.sha256")
  fi
}

drover_hermesc() {
  local sdk=$1
  if [[ -x "$client_root/node_modules/hermes-compiler/hermesc/osx-bin/hermesc" ]]; then
    printf '%s\n' "$client_root/node_modules/hermes-compiler/hermesc/osx-bin/hermesc"
    return
  fi
  if [[ -x "$sdk/hermes/destroot/bin/hermesc" ]]; then
    printf '%s\n' "$sdk/hermes/destroot/bin/hermesc"
    return
  fi
  echo "hermesc is missing. Install client npm packages or point DROVER_APPLE_SDK at the pinned Hermes tree." >&2
  return 1
}
