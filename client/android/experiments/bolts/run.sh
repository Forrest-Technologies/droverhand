#!/usr/bin/env bash
# Isolated Bolts 1.5.0 replacement experiment for #1836.
# Builds only bolts-tasks from pinned source in a temporary directory.
# Does not vendor, publish, or change the Android host Gradle files.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$ROOT/../../../.." && pwd)"
PINS="$ROOT/pins.json"
JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home}"
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"
ANDROID_HOME="${ANDROID_HOME:-/opt/homebrew/share/android-commandlinetools}"
ANDROID_JAR="${ANDROID_JAR:-$ANDROID_HOME/platforms/android-37.0/android.jar}"
SCRATCH="${BOLTS_EXPERIMENT_SCRATCH:-$(mktemp -d "${TMPDIR:-/tmp}/drover-bolts-exp.XXXXXX")}"
KEEP_SCRATCH="${BOLTS_EXPERIMENT_KEEP_SCRATCH:-0}"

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

if [[ ! -f "$ANDROID_JAR" ]]; then
  echo "missing android.jar at $ANDROID_JAR" >&2
  exit 1
fi

mkdir -p "$SCRATCH"/{src,build/classes,build/jar,jars,fresco,tests,cache}

python3 - "$PINS" "$SCRATCH" <<'PY'
import hashlib, json, os, sys, tarfile, urllib.request, zipfile, io, glob, subprocess, shutil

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
# Normalize timestamps so the scratch JAR hash is reproducible. This JAR is not published.
find "$SCRATCH/build/classes" -exec touch -t 201903111452 {} +
jar --create --file "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" --no-manifest -C "$SCRATCH/build/classes" .
CLASS_COUNT="$(jar tf "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" | grep -c '\.class$')"
if [[ "$CLASS_COUNT" != "36" ]]; then
  echo "expected 36 classes, got $CLASS_COUNT" >&2
  exit 1
fi
echo "scratch jar sha256 $(shasum -a 256 "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" | awk '{print $1}')"
echo "scratch jar bytes $(wc -c < "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" | tr -d ' ')"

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

python3 - "$BOLTS140" "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" <<'PY'
import subprocess, sys, zipfile
j14, j15 = sys.argv[1], sys.argv[2]

def classes(jar):
    with zipfile.ZipFile(jar) as z:
        return sorted(n[:-6].replace("/", ".") for n in z.namelist() if n.endswith(".class") and "$" not in n)

def public_api(jar, cls):
    out = subprocess.check_output(["javap", "-classpath", jar, "-public", cls], text=True)
    lines = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("Compiled") or line in {"}"}:
            continue
        if line.startswith("public class") or line.startswith("public interface") or line.startswith("public abstract"):
            continue
        lines.append(line)
    return set(lines)

c14, c15 = set(classes(j14)), set(classes(j15))
if c14 != c15:
    raise SystemExit(f"top-level class mismatch only140={sorted(c14-c15)} only150={sorted(c15-c14)}")
missing = []
extra = []
for cls in sorted(c14):
    a, b = public_api(j14, cls), public_api(j15, cls)
    missing += [f"{cls}: {m}" for m in sorted(a - b)]
    extra += [f"{cls}: {m}" for m in sorted(b - a)]
if missing or extra:
    raise SystemExit("public API mismatch\nmissing:\n" + "\n".join(missing) + "\nextra:\n" + "\n".join(extra))
print("public API matches bolts-tasks 1.4.0")
PY

find_aar() {
  local group_path="$1" version="$2" name="$3"
  local found
  found="$(find "$HOME/.gradle/caches/modules-2/files-2.1/$group_path/$version" -name "$name" | head -1 || true)"
  if [[ -z "$found" ]]; then
    echo "missing cached $name; resolve Fresco 3.7.0 once through the Android host or Maven" >&2
    exit 1
  fi
  printf '%s\n' "$found"
}

PIPE_AAR="$(find_aar com.facebook.fresco/imagepipeline 3.7.0 imagepipeline-3.7.0.aar)"
BASE_AAR="$(find_aar com.facebook.fresco/imagepipeline-base 3.7.0 imagepipeline-base-3.7.0.aar)"
FB_AAR="$(find_aar com.facebook.fresco/fbcore 3.7.0 fbcore-3.7.0.aar)"
MID_AAR="$(find_aar com.facebook.fresco/middleware 3.7.0 middleware-3.7.0.aar)"
CORE_AAR="$(find_aar androidx.core/core 1.16.0 core-1.16.0.aar)"

python3 - "$PINS" "$PIPE_AAR" "$BASE_AAR" "$FB_AAR" <<'PY'
import hashlib, json, sys
pins = json.load(open(sys.argv[1]))["fresco370"]
pairs = [
    (sys.argv[2], pins["imagepipelineAarSha256"]),
    (sys.argv[3], pins["imagepipelineBaseAarSha256"]),
    (sys.argv[4], pins["fbcoreAarSha256"]),
]
for path, expected in pairs:
    h = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if h != expected:
        raise SystemExit(f"{path} hash mismatch: {h}")
print("Fresco 3.7.0 AAR hashes match pins")
PY

unzip -p "$PIPE_AAR" classes.jar > "$SCRATCH/fresco/imagepipeline.jar"
unzip -p "$BASE_AAR" classes.jar > "$SCRATCH/fresco/imagepipeline-base.jar"
unzip -p "$FB_AAR" classes.jar > "$SCRATCH/fresco/fbcore.jar"
unzip -p "$MID_AAR" classes.jar > "$SCRATCH/fresco/middleware.jar"
unzip -p "$CORE_AAR" classes.jar > "$SCRATCH/fresco/androidx-core.jar"

python3 - "$SCRATCH/fresco/imagepipeline.jar" "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" "$BOLTS140" <<'PY'
import subprocess, sys, zipfile, re
pipe, j15, j14 = sys.argv[1], sys.argv[2], sys.argv[3]
needed = set()
with zipfile.ZipFile(pipe) as z:
    for name in z.namelist():
        if not name.endswith(".class"):
            continue
        data = z.read(name)
        if b"Lbolts/" not in data:
            continue
        cls = name[:-6].replace("/", ".")
        out = subprocess.check_output(["javap", "-classpath", pipe, "-c", "-p", cls], text=True)
        for line in out.splitlines():
            for match in re.finditer(r"bolts/([A-Za-z0-9$]+)\.([A-Za-z0-9$<>]+):(\S+)", line):
                needed.add((match.group(1).replace("/", "."), match.group(2), match.group(3)))
            if "class bolts/" in line or "interface bolts/" in line:
                pass
print("Fresco imagepipeline bolts member refs", len(needed))
for jar, label in ((j14, "1.4.0"), (j15, "1.5.0-scratch")):
    missing = []
    for owner, method, desc in sorted(needed):
        cls = "bolts." + owner.replace("$", "$")
        try:
            text = subprocess.check_output(["javap", "-classpath", jar, "-public", cls], text=True, stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError:
            missing.append(f"{cls} missing")
            continue
        simple = method
        if simple == "<init>":
            needle = cls.split(".")[-1].split("$")[-1] + "("
        else:
            needle = simple + "("
        if needle not in text and simple not in text:
            missing.append(f"{cls}.{method}{desc}")
    if missing:
        raise SystemExit(label + " missing Fresco refs:\n" + "\n".join(missing))
    print(label, "provides every Fresco imagepipeline bolts member")
PY

KOTLIN="$(find "$HOME/.gradle/caches/modules-2/files-2.1/org.jetbrains.kotlin/kotlin-stdlib/2.2.10" -name 'kotlin-stdlib-2.2.10.jar' | head -1)"
INFER="$(find "$HOME/.gradle/caches/modules-2/files-2.1/com.facebook.infer.annotation/infer-annotation/0.18.0" -name 'infer-annotation-0.18.0.jar' | head -1)"
JSR="$(find "$HOME/.gradle/caches/modules-2/files-2.1/com.google.code.findbugs/jsr305/3.0.2" -name 'jsr305-3.0.2.jar' | head -1)"
ANN="$(find "$HOME/.gradle/caches/modules-2/files-2.1/org.jetbrains.kotlin/kotlin-annotations-jvm" -name 'kotlin-annotations-jvm-*.jar' | head -1)"

mkdir -p "$SCRATCH/tests/shim" "$SCRATCH/tests/classes140" "$SCRATCH/tests/classes150"
javac --release 17 -d "$SCRATCH/tests/shim" \
  "$ROOT/shim/android/util/Base64.java" \
  "$ROOT/shim/android/os/Environment.java" \
  "$ROOT/shim/android/os/StatFs.java" \
  "$ROOT/shim/android/os/SystemClock.java"

TASK_CP_BASE="$ANDROID_JAR"
javac --release 17 -classpath "$BOLTS140:$TASK_CP_BASE" -d "$SCRATCH/tests/classes140" "$ROOT/java/TaskCompatTest.java"
javac --release 17 -classpath "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar:$TASK_CP_BASE" -d "$SCRATCH/tests/classes150" "$ROOT/java/TaskCompatTest.java"

echo "=== Task tests against bolts-tasks 1.4.0 ==="
java -classpath "$SCRATCH/tests/classes140:$BOLTS140:$ANDROID_JAR" TaskCompatTest
echo "=== Task tests against scratch bolts-tasks 1.5.0 ==="
java -classpath "$SCRATCH/tests/classes150:$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar:$ANDROID_JAR" TaskCompatTest

FRESCO_CP="$SCRATCH/tests/shim:$SCRATCH/fresco/fbcore.jar:$SCRATCH/fresco/imagepipeline-base.jar:$SCRATCH/fresco/imagepipeline.jar:$SCRATCH/fresco/middleware.jar:$SCRATCH/fresco/androidx-core.jar:$KOTLIN:$INFER:$JSR:$ANN:$ANDROID_JAR"
javac --release 17 -classpath "$FRESCO_CP:$BOLTS140" -d "$SCRATCH/tests/classes140" \
  "$ROOT/java/HeapBytes.java" "$ROOT/java/FrescoDiskCacheTest.java"
javac --release 17 -classpath "$FRESCO_CP:$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" -d "$SCRATCH/tests/classes150" \
  "$ROOT/java/HeapBytes.java" "$ROOT/java/FrescoDiskCacheTest.java"

echo "=== Fresco disk cache against bolts-tasks 1.4.0 ==="
java -classpath "$SCRATCH/tests/classes140:$FRESCO_CP:$BOLTS140" FrescoDiskCacheTest "$SCRATCH/cache/fresco-140"
echo "=== Fresco disk cache against scratch bolts-tasks 1.5.0 ==="
java -classpath "$SCRATCH/tests/classes150:$FRESCO_CP:$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" FrescoDiskCacheTest "$SCRATCH/cache/fresco-150"

echo "=== disposable release classpath substitution ==="
HOST="$SCRATCH/android-host"
rm -rf "$HOST"
mkdir -p "$HOST"
# Copy the Android host into scratch. Do not edit the real client/android Gradle files.
tar -C "$REPO/client/android" --exclude build --exclude app/build --exclude .gradle --exclude experiments -cf - . | tar -C "$HOST" -xf -
printf 'sdk.dir=%s\n' "$ANDROID_HOME" > "$HOST/local.properties"
if [[ -f "$REPO/client/android/local.properties" ]]; then
  cp "$REPO/client/android/local.properties" "$HOST/local.properties"
fi

run_release_print() {
  local init="$1"
  local out="$2"
  shift 2
  if ! (cd "$HOST" && ./gradlew -q :app:printReleaseRuntimeArtifacts --offline -I "$init" "$@") > "$out"; then
    (cd "$HOST" && ./gradlew -q :app:printReleaseRuntimeArtifacts -I "$init" "$@") > "$out"
  fi
}

run_release_print "$ROOT/gradle/print-release.init.gradle" "$SCRATCH/stock-release.txt"
run_release_print "$ROOT/gradle/substitute-bolts.init.gradle" "$SCRATCH/substituted-release.txt" \
  -PboltsJar="$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar"

python3 - "$SCRATCH/stock-release.txt" "$SCRATCH/substituted-release.txt" "$SCRATCH/build/jar/bolts-tasks-1.5.0-scratch.jar" <<'PY'
import sys
stock = open(sys.argv[1]).read().splitlines()
subst = open(sys.argv[2]).read().splitlines()
scratch = sys.argv[3]
print("stock bolts artifacts:")
for line in stock:
    if "bolts" in line.lower():
        print(" ", line)
print("substituted bolts artifacts:")
for line in subst:
    if "bolts" in line.lower() or "scratch.jar" in line:
        print(" ", line)
if not any("bolts-tasks-1.4.0.jar" in line for line in stock):
    raise SystemExit("stock release classpath did not resolve bolts-tasks 1.4.0")
if any("bolts-tasks-1.4.0.jar" in line for line in subst):
    raise SystemExit("substituted release classpath still contains bolts-tasks 1.4.0")
if not any(scratch in line or "bolts-tasks-1.5.0-scratch.jar" in line for line in subst):
    raise SystemExit("substituted release classpath did not pick up the scratch 1.5.0 jar")
print("release classpath substitution removed bolts-tasks 1.4.0")
PY

echo "EXPERIMENT_OK"
