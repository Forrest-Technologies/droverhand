#!/bin/bash
# Installs the package, walks through the app and removes it again. Usage: install-check.sh DEB PICTURES
#
# It changes the installed programs of this computer, so it runs only with CI=1.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
deb=$(realpath "$1")
pictures=$2
[ -n "${CI:-}" ] || { echo "Run this on a disposable computer with CI=1." >&2; exit 1; }

sudo apt-get install -y --no-install-recommends "$deb"
desktop-file-validate /usr/share/applications/com.forresttechnologies.drover.client.desktop
"$here/check-stage.sh" /usr/lib/droverhand
test -s /usr/share/doc/droverhand/copyright
# No one but the administrator can change the installed programs.
test -z "$(find /usr/lib/droverhand \( ! -user root -o -perm /022 \) ! -type l -print -quit)"

for mode in light dark; do
  options=(--mode "$mode")
  [ "$mode" = dark ] || options+=(--screen)
  # The system's Python has the accessibility library.
  "$here/session.sh" /usr/bin/python3 "$here/journey.py" /usr/bin/droverhand "$pictures" "${options[@]}"
done

sudo apt-get remove -y droverhand
for left in /usr/lib/droverhand /usr/bin/droverhand /usr/share/applications/com.forresttechnologies.drover.client.desktop; do
  if [ -e "$left" ]; then
    echo "Removing the package left $left." >&2
    exit 1
  fi
done
echo "The package check passed."
