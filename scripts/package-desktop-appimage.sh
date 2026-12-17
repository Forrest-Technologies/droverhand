#!/usr/bin/env bash
set -euo pipefail

publish_dir=${1:?publish directory is required}
output_dir=${2:?output directory is required}
version=${3:?version is required}

[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-preview\.[0-9]+)?$ ]]
test -x "$publish_dir/Drover.Native"
mkdir -p "$output_dir"

temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
curl -fsSL --retry 3 -o "$temp/appimagetool" \
  https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
curl -fsSL --retry 3 -o "$temp/runtime" \
  https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
(
  cd "$temp"
  sha256sum --check <<'SUMS'
ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  appimagetool
2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d  runtime
SUMS
)

app="$temp/DroverHand.AppDir"
mkdir -p "$app/usr/bin"
cp -a "$publish_dir"/. "$app/usr/bin/"
mkdir -p "$app/usr/share/licenses/appimage"
install -m 0644 licenses/appimage/*.txt "$app/usr/share/licenses/appimage/"
install -m 0644 assets/brandkit/03-platforms/web/icon-512.png "$app/drover.png"
cat > "$app/drover.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=DroverHand
Comment=Connect to a self-hosted DroverHand server
Exec=Drover.Native
Icon=drover
Terminal=false
Categories=Network;
DESKTOP
cat > "$app/AppRun" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail
exec "$(dirname "$(readlink -f "$0")")/usr/bin/Drover.Native" "$@"
LAUNCHER
chmod +x "$app/AppRun" "$temp/appimagetool"

package="$output_dir/drover-linux-x64-$version-unsigned.AppImage"
ARCH=x86_64 "$temp/appimagetool" --appimage-extract-and-run --runtime-file "$temp/runtime" "$app" "$package"

package="$(realpath "$package")"
(
  cd "$temp"
  "$package" --appimage-extract >/dev/null
  test -x squashfs-root/AppRun
  test -x squashfs-root/usr/bin/Drover.Native
  desktop-file-validate squashfs-root/drover.desktop
)
