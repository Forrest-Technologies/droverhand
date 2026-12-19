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
      if (gradle.startParameter.taskNames.contains(':app:bundleRelease') && android.buildTypes.release.signingConfig != null) {
        throw new GradleException("Run this audit without upload signing configured.")
      }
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
  echo "Checking unsigned APK and Play bundle with release lint enabled..."
  (
    cd "$ANDROID"
    ./gradlew :app:assembleRelease :app:bundleRelease --offline -I "$INIT" \
      -Pdrover.versionCode=1 -Pdrover.versionName=0.1.0
    python3 tools/verify-release.py app/build/outputs/bundle/release/app-release.aab \
      --app-build app/build --require-unsigned --version-code 1 --version-name 0.1.0 \
      --sbom app/build/outputs/sbom/drover-android-0.1.0-1.cdx.json
    python3 tools/verify-release.py app/build/outputs/apk/release/app-release-unsigned.apk \
      --app-build app/build --require-unsigned --version-code 1 --version-name 0.1.0
  )
  outputs="$ANDROID/app/build/outputs"
  python3 - "$AUDIT" "$outputs/apk/release/app-release-unsigned.apk" "$outputs/bundle/release/app-release.aab" << 'PY'
import hashlib, re, sys, zipfile
from pathlib import Path

expected = {}
for line in (Path(sys.argv[1]) / "native-arm64.sha256").read_text().splitlines():
    sha, name = line.split()
    expected[name] = sha

# Unlike the pinned AARs, the app module is built from this checkout.
build = Path(sys.argv[1]).parent / "app/build"
native = build / "intermediates/stripped_native_libs/release/stripReleaseDebugSymbols/out/lib"
modules = {}
for abi in ("arm64-v8a", "armeabi-v7a", "x86", "x86_64"):
    module = (native / abi / "libappmodules.so").read_bytes()
    if not module.startswith(b"\x7fELF") or b"JNI_OnLoad\0" not in module:
        raise SystemExit(f"Invalid app module for {abi}")
    modules[abi] = hashlib.sha256(module).hexdigest()
expected["libappmodules.so"] = modules["arm64-v8a"]

for package in map(Path, sys.argv[2:]):
    bundle = package.suffix == ".aab"
    prefix = "base/" if bundle else ""
    resources = "base/root/" if bundle else ""
    dex = "base/dex/" if bundle else ""
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
        for abi, digest in modules.items():
            entry = f"{prefix}lib/{abi}/libappmodules.so"
            if names.count(entry) != 1 or hashlib.sha256(z.read(entry)).hexdigest() != digest:
                raise SystemExit(f"{package.name} has a missing or mismatched {entry}")
        if not any(b"Lbolts/Task;" in z.read(n) for n in names if re.fullmatch(dex + r"classes[0-9]*\.dex", n)):
            raise SystemExit(f"{package.name} lacks a bolts.Task reference")
        for file in ("NOTICE", "publicsuffixes.gz"):
            if resources + "okhttp3/internal/publicsuffix/" + file not in names:
                raise SystemExit(f"{package.name} lacks OkHttp {file}")
        if any(n.startswith("META-INF/") and n.endswith((".SF", ".RSA", ".DSA", ".EC")) for n in names):
            raise SystemExit(f"{package.name} appears signed")
        actual = {Path(n).name: hashlib.sha256(z.read(n)).hexdigest() for n in names
                  if n.startswith(prefix + "lib/arm64-v8a/") and n.endswith(".so")}
        if actual != expected:
            raise SystemExit(f"{package.name} arm64 JNI hashes drifted: {actual}")
        notice_entry = ("base/assets/" if bundle else "assets/") + "THIRD-PARTY-NOTICES.txt"
        if notice_entry not in names:
            raise SystemExit(f"{package.name} is missing packaged {notice_entry}")
        notices = z.read(notice_entry).decode()
        for marker in (
            "Additional Grant of Patent Rights Version 2",
            "Mozilla Public License, v. 2.0",
            "Boost Software License 1.0",
            "libjpeg-turbo 2.1.5.1",
        ):
            if marker not in notices:
                raise SystemExit(f"{package.name} notices are missing {marker!r}")
    print(f"{package.name} contains the recorded dependencies. SHA-256 {hashlib.sha256(package.read_bytes()).hexdigest()}")
PY
fi
