#!/usr/bin/env bash
# Isolated OkHttp 4.9.2 public-suffix investigation for #1836.
# Does not change Gradle, audit fixtures, license policy, or the shipping host.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home}"
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"
PINS="$ROOT/pins.json"
SCRATCH=$(mktemp -d "${PUBLICSUFFIX_EXPERIMENT_SCRATCH:-${TMPDIR:-/tmp}}/drover-psl-exp.XXXXXX")
KEEP_SCRATCH="${PUBLICSUFFIX_EXPERIMENT_KEEP_SCRATCH:-0}"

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

mkdir -p "$SCRATCH"/{jars,classes,stripped,failclosed,out,rn}

python3 - "$PINS" "$SCRATCH" <<'PY'
import hashlib, json, os, sys, urllib.request, zipfile, glob

pins = json.load(open(sys.argv[1]))
scratch = sys.argv[2]
okhttp = pins["okhttp492"]

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()

def find_cached(group_path, version, name):
    matches = glob.glob(os.path.expanduser(f"~/.gradle/caches/modules-2/files-2.1/{group_path}/{version}/*/{name}"))
    return matches[0] if matches else None

jar = os.path.join(scratch, "jars", "okhttp-4.9.2.jar")
cached = find_cached("com.squareup.okhttp3/okhttp", "4.9.2", "okhttp-4.9.2.jar")
if cached and sha256(cached) == okhttp["jarSha256"]:
    open(jar, "wb").write(open(cached, "rb").read())
    print("used cached okhttp-4.9.2.jar")
else:
    print("fetch", okhttp["mavenUrl"])
    urllib.request.urlretrieve(okhttp["mavenUrl"], jar)
got = sha256(jar)
if got != okhttp["jarSha256"]:
    raise SystemExit(f"okhttp-4.9.2.jar hash mismatch: {got}")
print("okhttp sha256", got)

with zipfile.ZipFile(jar) as z:
    gz = z.read("okhttp3/internal/publicsuffix/publicsuffixes.gz")
    notice = z.read("okhttp3/internal/publicsuffix/NOTICE")
if hashlib.sha256(gz).hexdigest() != okhttp["publicsuffixesGzSha256"]:
    raise SystemExit("publicsuffixes.gz hash mismatch")
if len(gz) != okhttp["publicsuffixesGzBytes"]:
    raise SystemExit(f"publicsuffixes.gz size {len(gz)}")
if hashlib.sha256(notice).hexdigest() != okhttp["noticeSha256"]:
    raise SystemExit("NOTICE hash mismatch")
text = notice.decode()
if "Mozilla Public License" not in text or "publicsuffix.org" not in text:
    raise SystemExit("NOTICE is not the expected MPL public-suffix notice")
print("publicsuffixes.gz and NOTICE hashes match pins")

okio_pin = pins["okio"]["jarSha256"]
okio = find_cached("com.squareup.okio/okio", "2.9.0", "okio-jvm-2.9.0.jar")
if not okio:
    okio = os.path.join(scratch, "jars", "okio-jvm-2.9.0.jar")
    urllib.request.urlretrieve("https://repo1.maven.org/maven2/com/squareup/okio/okio-jvm/2.9.0/okio-jvm-2.9.0.jar", okio)
if sha256(okio) != okio_pin:
    # Accept any cached okio 2.x only after hash check against the pin; otherwise fetch 2.9.0.
    fetched = os.path.join(scratch, "jars", "okio-jvm-2.9.0.jar")
    if not os.path.exists(fetched):
        urllib.request.urlretrieve("https://repo1.maven.org/maven2/com/squareup/okio/okio-jvm/2.9.0/okio-jvm-2.9.0.jar", fetched)
    if sha256(fetched) != okio_pin:
        raise SystemExit(f"okio hash mismatch: {sha256(okio)}")
    okio = fetched
print("okio", okio)

kotlin = None
for version in ("2.2.10", "2.3.0", "1.4.10"):
    found = find_cached("org.jetbrains.kotlin/kotlin-stdlib", version, f"kotlin-stdlib-{version}.jar")
    if found:
        kotlin = found
        break
if not kotlin:
    matches = glob.glob(os.path.expanduser("~/.gradle/caches/modules-2/files-2.1/org.jetbrains.kotlin/kotlin-stdlib/*/*/kotlin-stdlib-*.jar"))
    matches = [m for m in matches if "sources" not in m]
    if not matches:
        raise SystemExit("missing kotlin-stdlib")
    kotlin = matches[0]
print("kotlin", kotlin)

rn_pin = pins["reactAndroid0882"]["releaseAarSha256"]
rn = find_cached("com.facebook.react/react-android", "0.88.2", "react-android-0.88.2-release.aar")
if not rn or sha256(rn) != rn_pin:
    raise SystemExit("cached react-android 0.88.2 release AAR missing or hash mismatch")
print("react-android sha256", rn_pin)

open(os.path.join(scratch, "cp.txt"), "w").write("\n".join([jar, okio, kotlin, rn]))
PY

STOCK_JAR="$SCRATCH/jars/okhttp-4.9.2.jar"
OKIO="$(sed -n '2p' "$SCRATCH/cp.txt")"
KOTLIN="$(sed -n '3p' "$SCRATCH/cp.txt")"
RN_AAR="$(sed -n '4p' "$SCRATCH/cp.txt")"
CP="$STOCK_JAR:$OKIO:$KOTLIN"

echo "=== inspect React Native 0.88.2 cookie wiring ==="
unzip -p "$RN_AAR" classes.jar > "$SCRATCH/rn/classes.jar"
python3 - "$SCRATCH/rn/classes.jar" "$STOCK_JAR" <<'PY'
import subprocess, sys, zipfile
rn, okhttp = sys.argv[1], sys.argv[2]
needles = {
    b"PublicSuffixDatabase": [],
    b"topPrivateDomain": [],
    b"Landroid/webkit/CookieManager": [],
    b"JavaNetCookieJar": [],
    b"ReactCookieJarContainer": [],
    b"NO_COOKIES": [],
}
with zipfile.ZipFile(rn) as z:
    for name in z.namelist():
        if not name.endswith(".class"):
            continue
        data = z.read(name)
        for needle, hits in needles.items():
            if needle in data:
                hits.append(name)
print("RN classes referencing CookieManager:", ", ".join(needles[b"Landroid/webkit/CookieManager"]) or "(none)")
print("RN classes referencing JavaNetCookieJar:", ", ".join(needles[b"JavaNetCookieJar"]) or "(none)")
print("RN classes referencing ReactCookieJarContainer:", ", ".join(needles[b"ReactCookieJarContainer"]) or "(none)")
print("RN classes referencing NO_COOKIES:", ", ".join(needles[b"NO_COOKIES"]) or "(none)")
print("RN classes referencing PublicSuffixDatabase:", ", ".join(needles[b"PublicSuffixDatabase"]) or "(none)")
print("RN classes referencing topPrivateDomain:", ", ".join(needles[b"topPrivateDomain"]) or "(none)")
if needles[b"PublicSuffixDatabase"] or needles[b"topPrivateDomain"]:
    raise SystemExit("React Native unexpectedly references OkHttp public-suffix internals")
if not needles[b"Landroid/webkit/CookieManager"]:
    raise SystemExit("React Native ForwardingCookieHandler no longer references CookieManager")
if not needles[b"JavaNetCookieJar"]:
    raise SystemExit("React Native no longer references JavaNetCookieJar")

with zipfile.ZipFile(okhttp) as z:
    refs = []
    for name in z.namelist():
        if name.endswith(".class") and b"PublicSuffixDatabase" in z.read(name):
            refs.append(name)
print("OkHttp classes referencing PublicSuffixDatabase:")
for name in refs:
    print(" ", name)
expected = {
    "okhttp3/internal/publicsuffix/PublicSuffixDatabase$Companion.class",
    "okhttp3/internal/publicsuffix/PublicSuffixDatabase$findMatchingRule$1.class",
    "okhttp3/internal/publicsuffix/PublicSuffixDatabase.class",
    "okhttp3/Cookie$Companion.class",
    "okhttp3/HttpUrl.class",
}
if set(refs) != expected:
    raise SystemExit(f"unexpected PublicSuffixDatabase refs: {sorted(set(refs) ^ expected)}")
print("OkHttp 4.9.2 public-suffix call sites are Cookie.parse and HttpUrl.topPrivateDomain")
PY

echo "=== compile tests ==="
javac --release 17 -encoding UTF-8 -classpath "$CP" -d "$SCRATCH/classes" \
  "$ROOT/java/CookieBoundaryTest.java" "$ROOT/java/UnsafeAlternativeProbe.java"

echo "=== stock ==="
java -classpath "$SCRATCH/classes:$CP" CookieBoundaryTest stock "$SCRATCH/out/stock.tsv"

echo "=== nocookies ==="
java -classpath "$SCRATCH/classes:$CP" CookieBoundaryTest nocookies "$SCRATCH/out/nocookies.tsv"

echo "=== stripped jar ==="
cp "$STOCK_JAR" "$SCRATCH/stripped/okhttp-4.9.2-stripped.jar"
zip -q -d "$SCRATCH/stripped/okhttp-4.9.2-stripped.jar" \
  okhttp3/internal/publicsuffix/publicsuffixes.gz \
  okhttp3/internal/publicsuffix/NOTICE
STRIPPED_CP="$SCRATCH/stripped/okhttp-4.9.2-stripped.jar:$OKIO:$KOTLIN"
java -classpath "$SCRATCH/classes:$STRIPPED_CP" CookieBoundaryTest stripped "$SCRATCH/out/stripped.tsv"

echo "=== fail-closed replacement ==="
mkdir -p "$SCRATCH/failclosed/classes"
javac --release 17 -encoding UTF-8 -d "$SCRATCH/failclosed/classes" \
  "$ROOT/replacement/okhttp3/internal/publicsuffix/PublicSuffixDatabase.java"
cp "$SCRATCH/stripped/okhttp-4.9.2-stripped.jar" "$SCRATCH/failclosed/okhttp-4.9.2-failclosed.jar"
jar uf "$SCRATCH/failclosed/okhttp-4.9.2-failclosed.jar" \
  -C "$SCRATCH/failclosed/classes" okhttp3/internal/publicsuffix/PublicSuffixDatabase.class \
  -C "$SCRATCH/failclosed/classes" okhttp3/internal/publicsuffix/PublicSuffixDatabase\$Companion.class
FAIL_CP="$SCRATCH/failclosed/okhttp-4.9.2-failclosed.jar:$OKIO:$KOTLIN"
python3 - "$SCRATCH/failclosed/okhttp-4.9.2-failclosed.jar" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    names = z.namelist()
if "okhttp3/internal/publicsuffix/publicsuffixes.gz" in names:
    raise SystemExit("fail-closed jar still contains publicsuffixes.gz")
if "okhttp3/internal/publicsuffix/NOTICE" in names:
    raise SystemExit("fail-closed jar still contains NOTICE")
print("fail-closed jar has neither publicsuffixes.gz nor NOTICE")
PY
java -classpath "$SCRATCH/classes:$FAIL_CP" CookieBoundaryTest failclosed "$SCRATCH/out/failclosed.tsv"

echo "=== unsafe alternatives ==="
java -classpath "$SCRATCH/classes" UnsafeAlternativeProbe | tee "$SCRATCH/out/unsafe.txt"

echo "=== fail-closed is not equivalent ==="
python3 - "$SCRATCH/out/stock.tsv" "$SCRATCH/out/failclosed.tsv" <<'PY'
import sys
stock = {line.split("\t")[0]: line.split("\t") for line in open(sys.argv[1]) if line[:1] in "BWEIP"}
fail = {line.split("\t")[0]: line.split("\t") for line in open(sys.argv[2]) if line[:1] in "BWEIP"}
narrowed = []
weakened = []
for cid, srow in stock.items():
    frow = fail[cid]
    if srow[6] == "accept" and frow[6] == "reject":
        narrowed.append(cid)
    if srow[6] == "reject" and frow[6] == "accept":
        weakened.append(cid)
print("narrowed", ",".join(narrowed))
print("weakened", ",".join(weakened) or "(none)")
if weakened:
    raise SystemExit("fail-closed accepted a cookie that stock rejected")
if "B03" not in narrowed or "B09" not in narrowed or "P02" not in narrowed:
    raise SystemExit("fail-closed did not narrow the expected registrable parent cookies")
print("fail-closed never broadened a stock reject, and it is not equivalent")
PY

echo "EXPERIMENT_OK"
