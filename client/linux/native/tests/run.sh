#!/bin/bash
# Checks the native code in a private session: once without a keyring and once with one.
# It uses no window and nothing of the person who runs it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
build=$here/../../build/native-check
cmake -S "$here" -B "$build" -G Ninja -DCMAKE_CXX_COMPILER=clang++
cmake --build "$build"

home=$(mktemp -d)
trap 'rm -rf "$home"' EXIT
export HOME=$home XDG_CONFIG_HOME=$home/config XDG_DATA_HOME=$home/data XDG_CACHE_HOME=$home/cache XDG_RUNTIME_DIR=$home/run
mkdir -m 700 "$XDG_RUNTIME_DIR"
# GLib keeps memory for the whole life of a program, which is no leak.
export ASAN_OPTIONS=detect_leaks=0

# The second part also runs when the first one fails.
code=0
dbus-run-session --config-file="$here/bus.conf" -- "$build/native_check" "$home/without" || code=1
dbus-run-session -- bash -c '
  printf sample | gnome-keyring-daemon --unlock --components=secrets >/dev/null
  "$0" "$1" keyring
' "$build/native_check" "$home/with" || code=1
exit $code
