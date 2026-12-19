#!/bin/sh
# Builds the OpenH264 library that decodes live avatar video, from its pinned source, into $1.
# Needs git, make, a C++ compiler and nasm. Leaves $1/lib/libopenh264.so.8 and the license text.
set -eu

version=2.6.0
commit=652bdb7719f30b52b08e506645a7322ff1b2cc6f
prefix="${1:?usage: build-openh264.sh <prefix>}"

source=$(mktemp -d)
trap 'rm -rf "$source"' EXIT
git clone --quiet --depth 1 --branch "v$version" https://github.com/cisco/openh264.git "$source"
# A tag can be moved. The commit names the content.
test "$(git -C "$source" rev-parse HEAD)" = "$commit"
make -s -C "$source" -j"$(nproc)" libopenh264.so
install -D -m 0755 "$source/libopenh264.so.$version" "$prefix/lib/libopenh264.so.8"
install -D -m 0644 "$source/LICENSE" "$prefix/share/licenses/openh264/LICENSE"
