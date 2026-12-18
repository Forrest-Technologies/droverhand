#!/usr/bin/env bash
# Reproducible release-classpath audit for client/android.
# Grants no license approval and does not sign or distribute an APK.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
ANDROID="$ROOT/client/android"
AUDIT="$ANDROID/audit"
PACKAGE_RELEASE=0

for arg in "$@"; do
  case "$arg" in
    --package-release) PACKAGE_RELEASE=1 ;;
    -h|--help)
      echo "Usage: $0 [--package-release]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${JAVA_HOME:-}" ]]; then
  if [[ -x /opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home/bin/java ]]; then
    export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
  fi
fi
if [[ -z "${JAVA_HOME:-}" || ! -x "$JAVA_HOME/bin/java" ]]; then
  echo "Set JAVA_HOME to JDK 21." >&2
  exit 1
fi
export PATH="$JAVA_HOME/bin:$PATH"

if [[ -z "${ANDROID_HOME:-}" && -d /opt/homebrew/share/android-commandlinetools ]]; then
  export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
fi
if [[ ! -f "$ANDROID/local.properties" && -n "${ANDROID_HOME:-}" ]]; then
  printf 'sdk.dir=%s\n' "$ANDROID_HOME" > "$ANDROID/local.properties"
fi

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "Missing command: $1" >&2; exit 1; }
}
need python3
need unzip
need shasum

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/android-release-audit.XXXXXX")"
trap 'rm -rf "$WORKDIR"' EXIT

INIT="$WORKDIR/print-release.gradle"
cat > "$INIT" << 'EOF'
allprojects {
  afterEvaluate {
    if (name == "app") {
      tasks.register("printReleaseRuntimeArtifacts") {
        doLast {
          def config = configurations.getByName("releaseRuntimeClasspath")
          config.incoming.resolutionResult.allComponents.each { c ->
            println "COMPONENT ${c.id.displayName}"
          }
          config.incoming.artifactView { }.artifacts.each { a ->
            println "ARTIFACT ${a.id.componentIdentifier.displayName} ${a.file.absolutePath}"
          }
        }
      }
    }
  }
}
EOF

echo "Resolving releaseRuntimeClasspath..."
(
  cd "$ANDROID"
  ./gradlew -q :app:printReleaseRuntimeArtifacts --offline -I "$INIT"
) > "$WORKDIR/resolved.txt"

python3 - "$AUDIT" "$WORKDIR" << 'PY'
import hashlib, sys, zipfile
from pathlib import Path

audit = Path(sys.argv[1])
work = Path(sys.argv[2])
resolved = (work / "resolved.txt").read_text().splitlines()

expected_components = [
    line.strip()
    for line in (audit / "release-runtime-classpath.txt").read_text().splitlines()
    if line.strip() and not line.startswith("#")
]
actual_components = [line.split(" ", 1)[1] for line in resolved if line.startswith("COMPONENT ")]
if actual_components != expected_components:
    missing = [c for c in expected_components if c not in actual_components]
    extra = [c for c in actual_components if c not in expected_components]
    raise SystemExit(
        "releaseRuntimeClasspath drifted.\n"
        f" missing: {missing}\n extra: {extra}\n"
        f" expected {len(expected_components)} got {len(actual_components)}"
    )

expected_hashes = {}
for line in (audit / "expected-release-artifacts.sha256").read_text().splitlines()[1:]:
    sha, coord, name, _bytes = line.split()
    key = (coord, name)
    if key in expected_hashes and expected_hashes[key] != sha:
        raise SystemExit(f"Inventory has conflicting hashes for {coord} {name}")
    expected_hashes[key] = sha

actual = {}
artifacts = {}
for line in resolved:
    if not line.startswith("ARTIFACT "):
        continue
    _, coord, path = line.split(" ", 2)
    p = Path(path)
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    key = (coord, p.name)
    if key in actual and actual[key] != digest:
        raise SystemExit(f"Resolved classpath has conflicting hashes for {coord} {p.name}")
    actual[key] = digest
    artifacts[coord] = p

if actual != expected_hashes:
    missing = sorted(set(expected_hashes) - set(actual))
    extra = sorted(set(actual) - set(expected_hashes))
    changed = sorted(k for k in expected_hashes.keys() & actual.keys() if expected_hashes[k] != actual[k])
    raise SystemExit(
        "Release artifact hashes drifted.\n"
        f" missing: {missing}\n extra: {extra}\n changed: {changed}"
    )

bolts = artifacts["com.parse.bolts:bolts-tasks:1.4.0"]
with zipfile.ZipFile(bolts) as z:
    names = z.namelist()
    if any(n.lower().endswith(("license", "patents", "notice")) or "license" in n.lower() or "patent" in n.lower() for n in names):
        raise SystemExit("bolts-tasks 1.4.0 JAR unexpectedly contains a license or patent file")
    if "bolts/Task.class" not in names:
        raise SystemExit("bolts-tasks 1.4.0 JAR is missing bolts/Task.class")

fresco = artifacts["com.facebook.fresco:imagepipeline:3.7.0"]
with zipfile.ZipFile(fresco) as aar:
    jar = zipfile.ZipFile(__import__("io").BytesIO(aar.read("classes.jar")))
    refs = [n for n in jar.namelist() if n.endswith(".class") and b"Lbolts/" in jar.read(n)]
    if not refs:
        raise SystemExit("Fresco imagepipeline no longer references bolts.Task; regenerate the audit")

okhttp = artifacts["com.squareup.okhttp3:okhttp:4.9.2"]
with zipfile.ZipFile(okhttp) as z:
    notice = z.read("okhttp3/internal/publicsuffix/NOTICE").decode()
    if "Mozilla Public License" not in notice:
        raise SystemExit("OkHttp public-suffix NOTICE no longer mentions MPL; regenerate the audit")
    if "okhttp3/internal/publicsuffix/publicsuffixes.gz" not in z.namelist():
        raise SystemExit("OkHttp JAR is missing publicsuffixes.gz")

def jni_hashes(aar_path, prefix="jni/arm64-v8a/"):
    out = {}
    with zipfile.ZipFile(aar_path) as z:
        for name in z.namelist():
            if name.startswith(prefix) and name.endswith(".so"):
                out[Path(name).name] = hashlib.sha256(z.read(name)).hexdigest()
    return out

shipped = {}
for coord in [
    "com.facebook.react:react-android:0.88.2",
    "com.facebook.hermes:hermes-android:260318099.0.5",
    "com.facebook.fresco:imagepipeline-native:3.7.0",
    "com.facebook.fresco:nativeimagefilters:3.7.0",
    "com.facebook.fresco:nativeimagetranscoder:3.7.0",
]:
    shipped.update(jni_hashes(artifacts[coord]))

expected_native = {}
for line in (audit / "native-arm64.sha256").read_text().splitlines():
    sha, name = line.split()
    expected_native[name] = sha
if shipped != expected_native:
    raise SystemExit(f"arm64 JNI hashes drifted.\n expected {expected_native}\n actual {shipped}")

hermes = artifacts["com.facebook.hermes:hermes-android:260318099.0.5"]
with zipfile.ZipFile(hermes) as z:
    so = z.read("jni/arm64-v8a/libhermesvm.so")
    for symbol in [b"hoost_make_fcontext", b"hoost_jump_fcontext", b"hoost_ontop_fcontext"]:
        if symbol not in so:
            raise SystemExit(f"stripped libhermesvm.so is missing {symbol.decode()}")
    prefab = z.read("prefab/modules/hermesvm/libs/android.arm64-v8a/libhermesvm.so")
    for needle in [
        b"boost_1_86_0",
        b"external/dragonbox",
        b"external/dtoa/dtoa.c",
        b"g_fmt.c",
        b"external/llvh",
        b"external/zip/src/zip.c",
    ]:
        if needle not in prefab:
            raise SystemExit(f"unstripped libhermesvm.so is missing {needle.decode()}")

notices = (audit / "THIRD-PARTY-NOTICES.txt").read_text()
for required in [
    "Additional Grant of Patent Rights Version 2",
    "Mozilla Public License, v. 2.0",
    "Boost Software License 1.0",
    "libjpeg-turbo 2.1.5.1",
]:
    if required not in notices:
        raise SystemExit(f"THIRD-PARTY-NOTICES.txt is missing {required!r}")

print(f"Checked {len(actual_components)} release modules and {len(actual)} artifacts.")
print("Bolts 1.4.0, Fresco bolts.Task references, OkHttp MPL data, and Hermes hoost symbols are present.")
print("This check grants no license approval.")
PY

if [[ "$PACKAGE_RELEASE" -eq 1 ]]; then
  echo "Packaging unsigned release APK (lint vital skipped; assembleRelease currently fails)..."
  (
    cd "$ANDROID"
    ./gradlew :app:packageRelease --offline \
      -x lintVitalAnalyzeRelease \
      -x lintVitalReportRelease \
      -x lintVitalRelease \
      -x generateReleaseLintVitalReportModel
  )
  APK="$ANDROID/app/build/outputs/apk/release/app-release-unsigned.apk"
  if [[ ! -f "$APK" ]]; then
    echo "Unsigned release APK was not produced." >&2
    exit 1
  fi
  python3 - "$APK" "$AUDIT" << 'PY'
import hashlib, sys, zipfile
from pathlib import Path
apk = Path(sys.argv[1])
audit = Path(sys.argv[2])
expected = {}
for line in (audit / "native-arm64.sha256").read_text().splitlines():
    sha, name = line.split()
    expected[name] = sha
with zipfile.ZipFile(apk) as z:
    names = z.namelist()
    if "classes.dex" not in names:
        raise SystemExit("APK is missing classes.dex")
    dex = z.read("classes.dex")
    if b"Lbolts/Task;" not in dex:
        raise SystemExit("APK classes.dex does not contain bolts.Task")
    if "okhttp3/internal/publicsuffix/NOTICE" not in names:
        raise SystemExit("APK is missing OkHttp public-suffix NOTICE")
    if "okhttp3/internal/publicsuffix/publicsuffixes.gz" not in names:
        raise SystemExit("APK is missing publicsuffixes.gz")
    if any(n.startswith("META-INF/") and n.endswith((".SF", ".RSA", ".DSA")) for n in names):
        raise SystemExit("APK appears signed; this audit expects an unsigned package")
    actual = {}
    for name in names:
        if name.startswith("lib/arm64-v8a/") and name.endswith(".so"):
            actual[Path(name).name] = hashlib.sha256(z.read(name)).hexdigest()
    if actual != expected:
        raise SystemExit(f"APK arm64 JNI hashes drifted.\n expected {expected}\n actual {actual}")
print(f"Unsigned APK {apk.name} SHA-256 {hashlib.sha256(apk.read_bytes()).hexdigest()}")
print("APK contains bolts.Task, OkHttp MPL data, and the recorded arm64 JNI libraries.")
PY
fi
