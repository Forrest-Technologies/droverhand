#!/bin/bash
# Packs dist/app as a Debian package and a plain archive in dist/packages. Usage: package.sh VERSION
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
version=${1:?Name the version of the build}
name=com.forresttechnologies.drover.client
architecture=$(dpkg --print-architecture)
case $architecture in
  amd64) family=x64 ;;
  arm64) family=arm64 ;;
  *) echo "There is no app for $architecture." >&2; exit 1 ;;
esac
out=$here/dist/packages
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
rm -rf "$out"
mkdir -p "$out"

tree=$work/tree
mkdir -p "$tree/usr/lib" "$tree/usr/bin" "$tree/usr/share/applications" "$tree/usr/share/doc/droverhand" "$tree/DEBIAN"
cp -R "$here/dist/app" "$tree/usr/lib/droverhand"
ln -s ../lib/droverhand/droverhand "$tree/usr/bin/droverhand"
cp "$here/package/$name.desktop" "$tree/usr/share/applications/"
ln -s ../../../lib/droverhand/THIRD-PARTY-NOTICES.txt "$tree/usr/share/doc/droverhand/copyright"
for size in 16 32 128 256 512; do
  folder=$tree/usr/share/icons/hicolor/${size}x$size/apps
  mkdir -p "$folder"
  cp "$root/assets/brandkit/03-platforms/macos/DroverHand.iconset/icon_${size}x$size.png" "$folder/$name.png"
done
chmod -R u+rwX,go+rX,go-w "$tree"

# The packages that hold the system libraries which the programs were linked with.
mkdir "$work/debian"
printf 'Source: droverhand\n\nPackage: droverhand\nArchitecture: any\n' >"$work/debian/control"
app=$tree/usr/lib/droverhand
needs=$(cd "$work" && dpkg-shlibdeps -O -l"$app" -e"$app/DroverHand" -e"$app/libhermesvm.so" -e"$app/libjsi.so" -e"$app/droverhand" -e"$app/Desktop/DroverHandDesktop" \
  -l"$app/Desktop/python/lib" | sed -n 's/^shlibs:Depends=//p')
[ -n "$needs" ]
cat >"$tree/DEBIAN/control" <<END
Package: droverhand
Version: $version
Architecture: $architecture
Maintainer: Forrest Technologies <https://github.com/Forrest-Technologies/droverhand/issues>
Installed-Size: $(du -sk --exclude=DEBIAN "$tree" | cut -f1)
Depends: $needs, at-spi2-core
Recommends: gnome-keyring
Section: net
Priority: optional
Homepage: https://github.com/Forrest-Technologies/droverhand
Description: DroverHand
 Chat with your bots, and let them use this computer when you share it.
END
deb=$out/DroverHand-Linux-$family.deb
dpkg-deb --root-owner-group -Zxz --build "$tree" "$deb"

# The same files for other systems. The person starts droverhand/droverhand.
mkdir "$work/plain"
cp -R "$app" "$work/plain/droverhand"
cp "$tree/usr/share/applications/$name.desktop" "$tree/usr/share/icons/hicolor/512x512/apps/$name.png" "$work/plain/droverhand/"
tar --sort=name --owner=0 --group=0 --numeric-owner -C "$work/plain" -cJf "$out/DroverHand-Linux-$family.tar.xz" droverhand
cd "$out"
for file in *.deb *.tar.xz; do sha256sum "$file" >"$file.sha256"; done
ls -l
