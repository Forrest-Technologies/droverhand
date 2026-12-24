#!/bin/bash
# Uses a small app through the pinned screen driver, on this Mac's own desktop. Takes a minute.
# The terminal needs the Accessibility and Screen Recording permissions, and the screen must be
# unlocked. Set PYTHON to the interpreter of the backend's environment.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
backend=$(cd "$here/../../../../../backend" && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT

app="$out/Fixture.app"
mkdir -p "$app/Contents/MacOS"
xcrun --sdk macosx swiftc -O -warnings-as-errors -target "$(uname -m)-apple-macos14.0" \
  "$here/Fixture.swift" -o "$app/Contents/MacOS/Fixture"
cp "$here/Info.plist" "$app/Contents/Info.plist"
codesign --sign - "$app"
PYTHONPATH="$backend" "${PYTHON:-$backend/.venv/bin/python}" -B "$here/check.py" "$app" "$out/log" "$out/driver"
