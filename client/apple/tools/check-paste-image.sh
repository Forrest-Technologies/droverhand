#!/bin/bash
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
xcrun --sdk macosx clang++ -std=c++20 -fobjc-arc -Wall -Wextra -Werror \
  -framework AppKit -framework ImageIO -framework UniformTypeIdentifiers \
  "$apple_root/tests/PasteImageCheck.mm" -o "$out/PasteImageCheck"
"$out/PasteImageCheck"
