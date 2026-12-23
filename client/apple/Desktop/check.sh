#!/bin/bash
# Builds the desktop helper and checks it alone, then through the class that the Mac app uses.
# Shares nothing: the helper pairs only with a test server on this computer, and the Keychain is a
# stand-in in memory.
# Set PYTHON to a CPython 3.13 when python3 is another version.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
client=$(cd "$here/../.." && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT

python3 -B "$client/desktop/build.py" "$out/Desktop"
program="$out/Desktop/DroverHandDesktop"
xcrun --sdk macosx clang++ -std=c++20 -fobjc-arc -Wall -Wextra -Werror -mmacosx-version-min=14.0 \
  -DDROVER_KEYCHAIN_TESTING=1 -framework Foundation -framework Security "$client/apple/Keychain.mm" \
  "$here/DroverDesktopHelper.mm" "$here/tests/DroverDesktopCheck.mm" -o "$out/check"
mkdir "$out/home"
HOME="$out/home" CFFIXED_USER_HOME="$out/home" "$out/check" "$program"
PYTHONPATH="$out/Desktop:$out/Desktop/packages" "${PYTHON:-python3}" -B "$client/desktop/test_helper.py" --program "$program"
