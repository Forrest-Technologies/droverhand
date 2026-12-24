#!/bin/bash
# Runs a command in a desktop session of its own. Usage: session.sh COMMAND...
#
# The session has a screen without a monitor, a window manager, a session bus with the accessibility
# service, an unlocked keyring, a login service that says the screen is not locked, and a new home
# folder. So the command cannot reach the windows, sign-ins or settings of the person who starts it.
# README.md lists the packages it needs.
set -euo pipefail

if [ "${1:-}" != --inside ]; then
  home=$(mktemp -d)
  trap 'rm -rf "$home"' EXIT
  mkdir -m 700 "$home/run"
  # A hidden field then shows the letter that was typed last, which no other program may read.
  mkdir -p "$home/.config/gtk-4.0"
  printf '[Settings]\ngtk-entry-password-hint-timeout=60000\n' >"$home/.config/gtk-4.0/settings.ini"
  # Nothing of the outer session goes in.
  env -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS -u XAUTHORITY -u DESKTOP_SESSION -u AT_SPI_BUS_ADDRESS \
    HOME="$home" XDG_CONFIG_HOME="$home/.config" XDG_DATA_HOME="$home/.local/share" XDG_CACHE_HOME="$home/.cache" \
    XDG_STATE_HOME="$home/.local/state" XDG_RUNTIME_DIR="$home/run" XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=X-Generic GDK_BACKEND=x11 \
    xvfb-run -a -s '-screen 0 1360x900x24 -nolisten tcp' dbus-run-session -- "$0" --inside "$@"
  exit
fi
shift

dbus-update-activation-environment --all
printf sample | gnome-keyring-daemon --unlock --components=secrets >/dev/null
openbox >"$HOME/openbox.log" 2>&1 &
gsettings set org.gnome.desktop.interface toolkit-accessibility true || true
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/system"
dbus-daemon --session --nofork --address="$DBUS_SYSTEM_BUS_ADDRESS" &
system=$!
trap 'kill "$system"' EXIT
until [ -S "$XDG_RUNTIME_DIR/system" ]; do sleep 0.1; done
/usr/bin/python3 -I "$(dirname "$0")/login.py" &
gdbus wait --address "$DBUS_SYSTEM_BUS_ADDRESS" --timeout 10 org.freedesktop.login1
"$@"
