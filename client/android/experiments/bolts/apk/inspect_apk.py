#!/usr/bin/env python3
"""Inspect a disposable debug APK for Bolts 1.4.0 vs the scratch 1.5.0 JAR."""

import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_dex(apk: Path, output: Path) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    paths = []
    with zipfile.ZipFile(apk) as archive:
        names = [name for name in archive.namelist() if name.endswith(".dex")]
        if not names:
            raise SystemExit("APK contains no dex files")
        so_names = [name for name in archive.namelist() if name.endswith("libnative-imagetranscoder.so")]
        assets = [name for name in archive.namelist() if name.endswith("bolts-probe.jpg")]
        print("apk", apk)
        print("apk sha256", sha256(apk))
        print("apk bytes", apk.stat().st_size)
        print("dex files", ", ".join(sorted(names)))
        print("native jpeg transcoder libs", len(so_names))
        print("probe jpeg assets", len(assets))
        if not so_names:
            raise SystemExit("APK is missing libnative-imagetranscoder.so")
        if not assets:
            raise SystemExit("APK is missing the scratch probe JPEG asset")
        if b"bolts-tasks-1.4.0" in b"".join(archive.read(name) for name in names):
            raise SystemExit("APK dex still names bolts-tasks 1.4.0")
        for name in sorted(names):
            path = output / name
            path.write_bytes(archive.read(name))
            paths.append(path)
    return paths


def d8_jar(d8: Path, android_jar: Path, jar: Path, output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(
        [str(d8), "--min-api", "24", "--lib", str(android_jar), "--output", str(output), str(jar)]
    )
    dex = output / "classes.dex"
    if not dex.is_file():
        raise SystemExit(f"d8 did not write {dex}")
    return dex


def task_fingerprint(dexdump: Path, dex_paths: list[Path]) -> list[tuple[str, str]]:
    lines = []
    for path in dex_paths:
        raw = subprocess.check_output([str(dexdump), str(path)], stderr=subprocess.DEVNULL)
        lines.extend(raw.decode("latin1").splitlines())
    collecting = False
    block = []
    for line in lines:
        if "Class descriptor  : 'Lbolts/Task;'" in line:
            collecting = True
        elif collecting and line.startswith("Class #"):
            break
        if collecting:
            block.append(line)
    if not block:
        raise SystemExit("dexdump did not find bolts.Task")
    methods = []
    name = None
    for line in block:
        if "name          :" in line:
            name = line.split(":", 1)[1].strip()
        if "insns size" in line and name:
            methods.append((name, line.split(":", 1)[1].strip()))
            name = None
    if not methods:
        raise SystemExit("dexdump found bolts.Task with no methods")
    return methods


def main() -> None:
    apk = Path(sys.argv[1])
    jar150 = Path(sys.argv[2])
    jar140 = Path(sys.argv[3])
    classpath = Path(sys.argv[4]).read_text().splitlines()
    android_home = Path(os.environ.get("ANDROID_HOME", "/opt/homebrew/share/android-commandlinetools"))
    build_tools = android_home / "build-tools/37.0.0"
    d8 = build_tools / "d8"
    dexdump = build_tools / "dexdump"
    android_jar = Path(os.environ.get("ANDROID_JAR", str(android_home / "platforms/android-37.0/android.jar")))

    print("scratch 1.5.0 jar sha256", sha256(jar150))
    print("maven 1.4.0 jar sha256", sha256(jar140))

    print("debug classpath bolts lines:")
    for line in classpath:
        if "bolts" in line.lower() or "scratch.jar" in line:
            print(" ", line)
    if any("bolts-tasks-1.4.0.jar" in line for line in classpath):
        raise SystemExit("debug classpath still contains bolts-tasks 1.4.0")
    if not any("bolts-tasks-1.5.0-scratch.jar" in line or str(jar150) in line for line in classpath):
        raise SystemExit("debug classpath did not pick up the scratch 1.5.0 jar")

    with tempfile.TemporaryDirectory(prefix="bolts-apk-") as tmp:
        root = Path(tmp)
        apk_fp = task_fingerprint(dexdump, extract_dex(apk, root / "apk"))
        fp140 = task_fingerprint(dexdump, [d8_jar(d8, android_jar, jar140, root / "140")])
        fp150 = task_fingerprint(dexdump, [d8_jar(d8, android_jar, jar150, root / "150")])
    print("apk Task methods", len(apk_fp))
    print("apk matches scratch 1.5.0", apk_fp == fp150)
    print("apk matches maven 1.4.0", apk_fp == fp140)
    if fp140 == fp150:
        raise SystemExit("1.4.0 and scratch 1.5.0 Task fingerprints are identical")
    if apk_fp != fp150:
        raise SystemExit("APK bolts.Task fingerprint does not match the scratch 1.5.0 JAR")
    if apk_fp == fp140:
        raise SystemExit("APK bolts.Task fingerprint still matches bolts-tasks 1.4.0")
    print("APK_BOLTS_150_OK")


if __name__ == "__main__":
    main()
