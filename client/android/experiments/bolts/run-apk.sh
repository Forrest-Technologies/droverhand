#!/usr/bin/env bash
# Disposable debug APK experiment for #1836/#1840.
# Builds the pinned Bolts 1.5.0 JAR, substitutes it into a scratch copy of the
# Android host, and writes a local debug APK. Does not change shipping Gradle
# files, license policy, audit fixtures, or signing credentials.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$ROOT/../../../.." && pwd)"
PINS="$ROOT/pins.json"
JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home}"
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"
ANDROID_HOME="${ANDROID_HOME:-/opt/homebrew/share/android-commandlinetools}"
ANDROID_JAR="${ANDROID_JAR:-$ANDROID_HOME/platforms/android-37.0/android.jar}"
SCRATCH=$(mktemp -d "${BOLTS_EXPERIMENT_SCRATCH:-${TMPDIR:-/tmp}}/drover-bolts-apk.XXXXXX")
KEEP_SCRATCH="${BOLTS_EXPERIMENT_KEEP_SCRATCH:-0}"
APK_OUT="${BOLTS_APK_OUT:-$SCRATCH/app-debug.apk}"

cleanup() {
  if [[ "$KEEP_SCRATCH" != "1" ]]; then
    rm -rf "$SCRATCH"
  else
    echo "scratch kept at $SCRATCH"
  fi
}
trap cleanup EXIT

need() {
  command -v "$1" >/dev/null || { echo "missing $1" >&2; exit 1; }
}

need java
need javac
need jar
need python3
need curl
need unzip
need shasum
need sips
need rsync
need "$ANDROID_HOME/build-tools/37.0.0/d8"
need "$ANDROID_HOME/build-tools/37.0.0/dexdump"

if [[ ! -f "$ANDROID_JAR" ]]; then
  echo "missing android.jar at $ANDROID_JAR" >&2
  exit 1
fi
if [[ ! -d "$REPO/client/node_modules/react-native" ]]; then
  echo "missing client/node_modules; run npm ci in client/" >&2
  exit 1
fi

mkdir -p "$SCRATCH"/{src,build/classes,build/jar,jars,http,tree}

python3 - "$PINS" "$SCRATCH" <<'PY'
import hashlib, json, os, sys, tarfile, urllib.request

pins = json.load(open(sys.argv[1]))
scratch = sys.argv[2]
up = pins["upstream"]

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()

tarball = os.path.join(scratch, "src", "Bolts-Android-1.5.0.tar.gz")
print("fetch", up["tagTarballUrl"])
urllib.request.urlretrieve(up["tagTarballUrl"], tarball)
got = sha256(tarball)
if got != up["tagTarballSha256"]:
    raise SystemExit(f"tag tarball hash mismatch: {got}")
print("tarball sha256", got)

extract = os.path.join(scratch, "src", "extract")
os.makedirs(extract, exist_ok=True)
with tarfile.open(tarball) as tf:
    tf.extractall(extract)
roots = [os.path.join(extract, name) for name in os.listdir(extract)]
if len(roots) != 1:
    raise SystemExit(f"unexpected tarball roots: {roots}")
src = roots[0]
license_path = os.path.join(src, "LICENSE")
if sha256(license_path) != up["licenseSha256"]:
    raise SystemExit("LICENSE hash mismatch")
license_text = open(license_path).read()
if "MIT License" not in license_text or "Facebook, Inc." not in license_text:
    raise SystemExit("LICENSE is not the expected MIT text")
if os.path.exists(os.path.join(src, "PATENTS")):
    raise SystemExit("1.5.0 tree unexpectedly contains PATENTS")
for extra in ("NOTICE", "NOTICE.txt", "COPYING", "THIRD_PARTY_LICENSES"):
    if os.path.exists(os.path.join(src, extra)):
        raise SystemExit(f"unexpected bundled terms file {extra}")
for rel, expected in up["sourceSha256"].items():
    path = os.path.join(src, rel)
    got = sha256(path)
    if got != expected:
        raise SystemExit(f"{rel} hash mismatch: {got}")
    header = open(path).read().split("package ", 1)[0]
    if "MIT license" not in header or "PATENTS" in header:
        raise SystemExit(f"{rel} header is not MIT-only")
print("source provenance and MIT headers verified")
open(os.path.join(scratch, "src", "root.txt"), "w").write(src)
PY

SRC="$(cat "$SCRATCH/src/root.txt")"
echo "compile bolts-tasks from verified source"
find "$SRC/bolts-tasks/src/main/java" -name '*.java' | sort > "$SCRATCH/build/sources.list"
javac --release 8 -encoding UTF-8 -classpath "$ANDROID_JAR" -d "$SCRATCH/build/classes" @"$SCRATCH/build/sources.list"
find "$SCRATCH/build/classes" -exec touch -t 201903111452 {} +
jar --create --file "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" --no-manifest -C "$SCRATCH/build/classes" .
CLASS_COUNT="$(jar tf "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" | grep -c '\.class$')"
if [[ "$CLASS_COUNT" != "36" ]]; then
  echo "expected 36 classes, got $CLASS_COUNT" >&2
  exit 1
fi
SCRATCH_JAR="$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar"
echo "scratch jar sha256 $(shasum -a 256 "$SCRATCH_JAR" | awk '{print $1}')"
echo "scratch jar bytes $(wc -c < "$SCRATCH_JAR" | tr -d ' ')"

BOLTS140="$SCRATCH/jars/bolts-tasks-1.4.0.jar"
if [[ -f "$HOME/.gradle/caches/modules-2/files-2.1/com.parse.bolts/bolts-tasks/1.4.0"/*/bolts-tasks-1.4.0.jar ]]; then
  cp "$(echo "$HOME/.gradle/caches/modules-2/files-2.1/com.parse.bolts/bolts-tasks/1.4.0"/*/bolts-tasks-1.4.0.jar)" "$BOLTS140"
else
  curl -fsSL -o "$BOLTS140" "https://repo1.maven.org/maven2/com/parse/bolts/bolts-tasks/1.4.0/bolts-tasks-1.4.0.jar"
fi
GOT140="$(shasum -a 256 "$BOLTS140" | awk '{print $1}')"
EXPECT140="$(python3 -c 'import json; print(json.load(open("'"$PINS"'"))["shippedBolts140"]["jarSha256"])')"
if [[ "$GOT140" != "$EXPECT140" ]]; then
  echo "bolts-tasks 1.4.0 hash mismatch: $GOT140" >&2
  exit 1
fi

python3 - "$SCRATCH/http/probe.ppm" <<'PY'
import sys
path = sys.argv[1]
width = height = 640
rows = []
for y in range(height):
    row = []
    for x in range(width):
        if 80 <= x < 560 and 80 <= y < 560:
            row.extend((32, 168, 140) if ((x // 40) + (y // 40)) % 2 == 0 else (18, 92, 84))
        else:
            row.extend((232, 112, 48))
    rows.append(bytes(row))
with open(path, "wb") as out:
    out.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
    out.write(b"".join(rows))
PY
sips -s format jpeg "$SCRATCH/http/probe.ppm" --out "$SCRATCH/http/probe.jpg" >/dev/null
echo "probe jpeg sha256 $(shasum -a 256 "$SCRATCH/http/probe.jpg" | awk '{print $1}')"
echo "probe jpeg bytes $(wc -c < "$SCRATCH/http/probe.jpg" | tr -d ' ')"

TREE="$SCRATCH/tree"
mkdir -p "$TREE/client"
rsync -a --delete \
  --exclude node_modules \
  --exclude android \
  --exclude dist \
  --exclude .DS_Store \
  "$REPO/client/" "$TREE/client/"
# APFS clone keeps Metro on a real directory without duplicating package bytes.
if ! cp -cR "$REPO/client/node_modules" "$TREE/client/node_modules"; then
  rsync -a "$REPO/client/node_modules/" "$TREE/client/node_modules/"
fi
ln -s "$REPO/licenses" "$TREE/licenses"
ln -s "$REPO/assets" "$TREE/assets"
mkdir -p "$TREE/client/android"
tar -C "$REPO/client/android" \
  --exclude build --exclude app/build --exclude .gradle --exclude experiments \
  --exclude keystore.properties --exclude "*.jks" --exclude "*.keystore" \
  --exclude "*.p12" --exclude local.properties \
  -cf - . | tar -C "$TREE/client/android" -xf -
printf 'sdk.dir=%s\n' "$ANDROID_HOME" > "$TREE/client/android/local.properties"

HOST="$TREE/client/android"
cp "$TREE/client/index.android.js" "$TREE/client/index.android.stock.js"
cp "$ROOT/apk/index.android.js" "$TREE/client/index.android.js"
cp "$ROOT/apk/BoltsProbe.js" "$TREE/client/BoltsProbe.js"
cp "$ROOT/apk/BoltsProbeActivity.kt" "$HOST/app/src/main/java/com/forresttechnologies/drover/react/BoltsProbeActivity.kt"
cp "$ROOT/apk/network_security_config.xml" "$HOST/app/src/main/res/xml/network_security_config.xml"
mkdir -p "$HOST/app/src/main/assets"
cp "$SCRATCH/http/probe.jpg" "$HOST/app/src/main/assets/bolts-probe.jpg"

python3 - "$HOST/app/build.gradle.kts" "$HOST/app/src/main/AndroidManifest.xml" <<'PY'
from pathlib import Path
import sys

gradle = Path(sys.argv[1])
text = gradle.read_text()
old = 'val debugApplicationId = "com.forresttechnologies.drover.client.dev"'
new = 'val debugApplicationId = "com.forresttechnologies.drover.bolts.experiment"'
if old not in text:
    raise SystemExit("scratch Gradle file did not contain the debug application id")
gradle.write_text(text.replace(old, new, 1))

manifest = Path(sys.argv[2])
xml = manifest.read_text()
needle = "        <provider"
insert = '''        <activity
            android:name=".BoltsProbeActivity"
            android:exported="true"
            android:theme="@style/Theme.DroverHand" />

'''
if needle not in xml:
    raise SystemExit("scratch manifest did not contain the FileProvider block")
if "BoltsProbeActivity" not in xml:
    manifest.write_text(xml.replace(needle, insert + needle, 1))
print("scratch host overlays applied")
PY

echo "=== stock debug classpath ==="
(
  cd "$HOST"
  ./gradlew -q :app:printDebugRuntimeArtifacts --offline -I "$ROOT/gradle/print-debug.init.gradle" \
    || ./gradlew -q :app:printDebugRuntimeArtifacts -I "$ROOT/gradle/print-debug.init.gradle"
) > "$SCRATCH/stock-debug.txt"
python3 - "$SCRATCH/stock-debug.txt" <<'PY'
import sys
lines = open(sys.argv[1]).read().splitlines()
print("stock bolts artifacts:")
found = False
for line in lines:
    if "bolts" in line.lower():
        print(" ", line)
        found = True
if not any("bolts-tasks-1.4.0.jar" in line for line in lines):
    raise SystemExit("stock debug classpath did not resolve bolts-tasks 1.4.0")
print("stock debug classpath still resolves bolts-tasks 1.4.0")
PY

echo "=== substituted debug classpath and APK ==="
(
  cd "$HOST"
  ./gradlew -q :app:printDebugRuntimeArtifacts :app:assembleDebug --offline \
    -I "$ROOT/gradle/substitute-bolts-debug.init.gradle" \
    -PboltsJar="$SCRATCH_JAR" \
    || ./gradlew -q :app:printDebugRuntimeArtifacts :app:assembleDebug \
    -I "$ROOT/gradle/substitute-bolts-debug.init.gradle" \
    -PboltsJar="$SCRATCH_JAR"
) > "$SCRATCH/substituted-debug.txt"

BUILT="$HOST/app/build/outputs/apk/debug/app-debug.apk"
if [[ ! -f "$BUILT" ]]; then
  echo "debug APK was not produced" >&2
  exit 1
fi
mkdir -p "$(dirname "$APK_OUT")"
cp "$BUILT" "$APK_OUT"
echo "debug apk $APK_OUT"
echo "debug apk sha256 $(shasum -a 256 "$APK_OUT" | awk '{print $1}')"

python3 "$ROOT/apk/inspect_apk.py" "$APK_OUT" "$SCRATCH_JAR" "$BOLTS140" "$SCRATCH/substituted-debug.txt"

# Confirm the real host Gradle files were not edited.
if ! git -C "$REPO" diff --quiet -- client/android/app/build.gradle.kts client/android/settings.gradle.kts client/android/build.gradle.kts; then
  echo "shipping Android Gradle files changed" >&2
  exit 1
fi

echo "APK_EXPERIMENT_OK"
echo "http jpeg $SCRATCH/http/probe.jpg"
if [[ "$KEEP_SCRATCH" == "1" ]]; then
  echo "serve with: python3 -m http.server 18765 --directory $SCRATCH/http"
fi
