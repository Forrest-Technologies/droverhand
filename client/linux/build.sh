#!/bin/bash
# Builds the Linux app for this computer's processor family. Usage: build.sh VERSION
#
# The app is in dist/app afterwards. README.md lists the packages it needs. The first build compiles
# the JavaScript engine and React Native, which takes a while. DROVER_THIRD_PARTY names a
# folder that keeps their sources and the engine for the next build.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
client=$(dirname "$here")
version=${1:?Name a version, such as 0.1.0}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Not a version: $version" >&2; exit 1; }
modules=$here/node_modules
third=${DROVER_THIRD_PARTY:-$here/build/third_party}
native=$here/build/native
stage=$here/dist/app
jobs=${BUILD_JOBS:-$(nproc)}

python3 -B "$here/tools/sources.py" "$third"
# The script wants yarn, and would fetch one that nobody pinned.
PATH=$modules/.bin:$PATH BASALT_THIRD_PARTY=$third BUILD_JOBS=$jobs bash "$modules/basalt-core/native/bootstrap.sh" "$modules/react-native"

# The packages come unchanged from the registry. A second build finds the patch in place.
fix=(patch -p1 -F0 -s -f -d "$modules/basalt-gtk" -i "$here/patches/basalt-gtk.patch")
if ! "${fix[@]}" -R --dry-run >/dev/null 2>&1; then
  "${fix[@]}" --dry-run || {
    echo "The patch does not fit. After a change of the patch, run npm ci in client/linux." >&2
    exit 1
  }
  "${fix[@]}"
fi

cmake -S "$modules/basalt-gtk/native" -B "$native" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
  -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON "-DCMAKE_INSTALL_RPATH=\$ORIGIN" \
  -DRN_DIR="$modules/react-native" -DBASALT_CORE_DIR="$modules/basalt-core/native" \
  -DBASALT_THIRD_PARTY="$third" -DBASALT_PACKAGES="$here" -DDROVER_VERSION="$version" \
  ${CMAKE_LAUNCHER:+-DCMAKE_C_COMPILER_LAUNCHER="$CMAKE_LAUNCHER" -DCMAKE_CXX_COMPILER_LAUNCHER="$CMAKE_LAUNCHER"}
# Only this program. The framework's own tools do not contain the app's modules.
cmake --build "$native" --target basalt_gtk -j "$jobs"

rm -rf "$stage"
mkdir -p "$stage"
node "$here/bundle.cjs" "$stage/drover.jsbundle"
install -m 755 "$native/basalt_gtk" "$stage/DroverHand"
# React Native always builds the second one as a library of its own.
install -m 644 "$(find "$third/hermes-build" -name libhermesvm.so -type f | head -n 1)" "$stage/libhermesvm.so"
install -m 644 "$(find "$native" -name libjsi.so -type f | head -n 1)" "$stage/libjsi.so"
read -ra flags <<<"$(pkg-config --cflags --libs gio-2.0)"
clang -std=c17 -O2 -Wall -Wextra -Werror "$here/native/launch.c" "${flags[@]}" -o "$stage/droverhand"
strip --strip-unneeded "$stage/DroverHand" "$stage/libhermesvm.so" "$stage/libjsi.so" "$stage/droverhand"
VERSION=$version node -p 'JSON.stringify({ ...require(process.argv[1]), version: process.env.VERSION }, null, 2)' \
  "$here/app.identity.json" >"$stage/app.identity.json"
python3 -B "$client/desktop/build.py" "$stage/Desktop"
python3 -B "$here/tools/notices.py" "$stage"
"$here/tools/check-stage.sh" "$stage"
echo "Built $stage"
