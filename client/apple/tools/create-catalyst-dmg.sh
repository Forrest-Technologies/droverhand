#!/bin/bash
# Put a Catalyst app beside an Applications shortcut in a disk image. Does not sign.
set -euo pipefail
app=${1:?DroverHand.app path is required}
dmg=${2:?output disk image path is required}

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
ditto "$app" "$stage/DroverHand.app"
ln -s /Applications "$stage/Applications"
# hdiutil create sometimes fails with "Resource busy" while the system still holds the staged files.
for attempt in 1 2 3 4; do
  if hdiutil create -volname DroverHand -srcfolder "$stage" -ov -format UDZO "$dmg" >&2; then
    break
  fi
  if ((attempt == 4)); then
    echo "hdiutil create failed $attempt times" >&2
    exit 1
  fi
  echo "hdiutil create failed; trying again in $((attempt * 5)) s" >&2
  sleep $((attempt * 5))
done
