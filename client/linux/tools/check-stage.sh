#!/bin/bash
# Refuses a staged app that would not start on another computer. Usage: check-stage.sh STAGE
set -euo pipefail
stage=$(cd "$1" && pwd)
code=0
for file in DroverHand droverhand libhermesvm.so libjsi.so; do
  if ldd "$stage/$file" | grep -E 'not found|/build/|/node_modules/'; then
    echo "$file needs a library that the app does not carry and no package offers." >&2
    code=1
  fi
  if readelf -d "$stage/$file" | grep -E 'R(UN)?PATH' | grep -vF '[$ORIGIN]'; then
    echo "$file looks for libraries outside the app." >&2
    code=1
  fi
done
if ! readelf -d "$stage/Desktop/DroverHandDesktop" | grep -qF '(RPATH)'; then
  echo "Desktop control could load another Python from LD_LIBRARY_PATH." >&2
  code=1
fi
exit $code
