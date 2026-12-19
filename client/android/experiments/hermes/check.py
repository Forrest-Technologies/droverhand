#!/usr/bin/env python3
"""Reproduce the Android Hermes ZIP/miniz inspection for #1836."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PINS = json.loads((ROOT / "pins.json").read_text())
ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_cached(name: str) -> Path | None:
    cache = Path.home() / ".gradle/caches/modules-2/files-2.1/com.facebook.hermes/hermes-android/260318099.0.5"
    if not cache.is_dir():
        return None
    matches = list(cache.glob(f"*/{name}"))
    return matches[0] if matches else None


def resolve_aar(kind: str, scratch: Path) -> Path:
    pin = PINS["hermesAndroid"][kind]
    cached = find_cached(pin["file"])
    if cached and sha256_file(cached) == pin["sha256"]:
        return cached
    dest = scratch / pin["file"]
    print("fetch", pin["mavenUrl"])
    urllib.request.urlretrieve(pin["mavenUrl"], dest)
    got = sha256_file(dest)
    if got != pin["sha256"]:
        raise SystemExit(f"{pin['file']} hash mismatch: {got}")
    return dest


def fetch_upstream(scratch: Path) -> None:
    base = "https://raw.githubusercontent.com/facebook/hermes/hermes-v260318099.0.5/"
    src = scratch / "upstream"
    src.mkdir(parents=True, exist_ok=True)
    for rel, expected in PINS["upstreamSourceSha256"].items():
        dest = src / rel.replace("/", "__")
        urllib.request.urlretrieve(base + rel, dest)
        got = sha256_file(dest)
        if got != expected:
            raise SystemExit(f"{rel} hash mismatch: {got}")
    cmake = (src / "lib__CMakeLists.txt").read_text()
    compiler = (src / "lib__CompilerDriver__CMakeLists.txt").read_text()
    driver = (src / "lib__CompilerDriver__CompilerDriver.cpp").read_text()
    android = (src / "android__build.gradle.kts").read_text()
    root = (src / "CMakeLists.txt").read_text()
    stack = (src / "lib__Support__StackExecutor.cpp").read_text()
    apple = (src / "utils__build-apple-framework.sh").read_text()
    if "zip_obj" not in cmake or "--whole-archive" not in cmake:
        raise SystemExit("lib/CMakeLists.txt no longer whole-archives zip_obj into hermesvm")
    if "LINK_OBJLIBS" not in compiler or "zip" not in compiler:
        raise SystemExit("CompilerDriver no longer links zip")
    if "zip_open(" not in driver:
        raise SystemExit("CompilerDriver.cpp no longer calls zip_open")
    if "HERMES_ALLOW_BOOST_CONTEXT" in android:
        raise SystemExit("stock Android Hermes Gradle now sets HERMES_ALLOW_BOOST_CONTEXT")
    if "HERMES_ALLOW_BOOST_CONTEXT" not in root:
        raise SystemExit("root CMakeLists.txt lost HERMES_ALLOW_BOOST_CONTEXT")
    if "SerialExecutor" not in stack or "HERMES_USE_BOOST_CONTEXT" not in stack:
        raise SystemExit("StackExecutor.cpp fallback is no longer the SerialExecutor path")
    if "-DHERMES_ALLOW_BOOST_CONTEXT=0" not in apple:
        raise SystemExit("Apple framework script no longer disables Boost.Context for Catalyst")
    print("upstream link evidence matches pins")


def assert_abi(flavor: str, abi: str, rec: dict, pins: dict) -> None:
    pin = pins[abi]
    if rec["strippedSha256"] != pin["strippedSha256"]:
        raise SystemExit(f"{flavor} {abi} stripped hash mismatch")
    if rec["unstrippedSha256"] != pin["unstrippedSha256"]:
        raise SystemExit(f"{flavor} {abi} unstripped hash mismatch")
    if rec["strippedBuildId"] != pin["buildId"] or rec["unstrippedBuildId"] != pin["buildId"]:
        raise SystemExit(f"{flavor} {abi} build-id mismatch")
    if rec["strippedHasDebug"] or not rec["unstrippedHasDebug"]:
        raise SystemExit(f"{flavor} {abi} strip/debug layout unexpected")
    if not all(rec["loadableSectionsMatch"].values()):
        raise SystemExit(f"{flavor} {abi} stripped and unstripped loadable sections differ")
    if not all(rec["hoostExports"].values()):
        raise SystemExit(f"{flavor} {abi} stripped library lost hoost exports")
    if rec["strippedZipPath"] or not rec["unstrippedZipPath"]:
        raise SystemExit(f"{flavor} {abi} ZIP path evidence unexpected")
    if any(rec["strippedZipStrings"].values()) or any(rec["unstrippedZipStrings"].values()):
        raise SystemExit(f"{flavor} {abi} ZIP/miniz runtime strings are present")
    if rec["strippedCrcTable"] or rec["unstrippedCrcTable"]:
        raise SystemExit(f"{flavor} {abi} miniz CRC table is present")
    if rec["compilerDriverCompileUnits"] != 0:
        raise SystemExit(f"{flavor} {abi} CompilerDriver.cpp is in libhermesvm DWARF")
    if len(rec["zipCompileUnits"]) != 1:
        raise SystemExit(f"{flavor} {abi} expected one zip.c compile unit")
    zip_cu = rec["zipCompileUnits"][0]
    if zip_cu["hasLowPc"] or zip_cu["hasRanges"] or zip_cu["hasLocation"] or zip_cu["namedSubprograms"]:
        raise SystemExit(f"{flavor} {abi} zip.c DWARF still describes live code or data")
    live_dtoa = [u for u in rec["dtoaCompileUnits"] if u["compileUnit"].endswith("external/dtoa/dtoa.c") and u["hasLowPc"]]
    if not live_dtoa:
        raise SystemExit(f"{flavor} {abi} control dtoa.c CU lost its live DWARF")
    if rec["boostCompileUnitCount"] < 1 or not rec["boostHasLowPc"]:
        raise SystemExit(f"{flavor} {abi} Boost.Context DWARF is not live")


def main() -> int:
    keep = os.environ.get("HERMES_EXPERIMENT_KEEP_SCRATCH") == "1"
    scratch = Path(tempfile.mkdtemp(prefix="drover-hermes-exp."))
    try:
        release = resolve_aar("releaseAar", scratch)
        debug = resolve_aar("debugAar", scratch)
        fetch_upstream(scratch)
        raw = scratch / "inspect.json"
        subprocess.check_call(
            [
                sys.executable,
                str(ROOT / "inspect.py"),
                "--release-aar",
                str(release),
                "--debug-aar",
                str(debug),
                "--scratch",
                str(scratch / "elf"),
                "--out",
                str(raw),
            ]
        )
        report = json.loads(raw.read_text())
        if report["release"]["sha256"] != PINS["hermesAndroid"]["releaseAar"]["sha256"]:
            raise SystemExit("release AAR hash mismatch")
        if report["debug"]["sha256"] != PINS["hermesAndroid"]["debugAar"]["sha256"]:
            raise SystemExit("debug AAR hash mismatch")
        for abi in ABIS:
            assert_abi("release", abi, report["release"]["abis"][abi], PINS["releaseNative"])
            assert_abi("debug", abi, report["debug"]["abis"][abi], PINS["debugNative"])
        summary = {
            "releaseAarSha256": report["release"]["sha256"],
            "debugAarSha256": report["debug"]["sha256"],
            "releaseBuildIds": {abi: report["release"]["abis"][abi]["strippedBuildId"] for abi in ABIS},
            "debugBuildIds": {abi: report["debug"]["abis"][abi]["strippedBuildId"] for abi in ABIS},
            "zipShipsInLoadableImage": False,
            "boostContextShips": True,
        }
        evidence = ROOT / "evidence" / "inspect-summary.json"
        evidence.write_text(json.dumps(summary, indent=2) + "\n")
        print("ZIP/miniz code does not ship in stripped or unstripped loadable images.")
        print("Boost.Context still ships on every inspected ABI.")
        print("CHECK_OK")
        return 0
    finally:
        if keep:
            print("scratch kept at", scratch)
        else:
            subprocess.check_call(["rm", "-rf", str(scratch)])


if __name__ == "__main__":
    sys.exit(main())
