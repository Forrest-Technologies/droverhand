#!/usr/bin/env python3
"""Reproduce the Apple Hermes ZIP/miniz and SocketRocket notice inspection.

Reads the pinned SDK in place. Does not rebuild Hermes, change notices,
grant a license approval, or talk to a device.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPLE_ROOT = ROOT.parent
PINS = json.loads((ROOT / "pins.json").read_text())
ZIP_STRINGS = (
    b"invalid zip mode",
    b"invalid zip archive name",
    b"cannot initialize tdefl compressor",
    b"extracting data using no memory allocation",
    b"cannot write to central dir",
    b"no zip 64 support",
    b"Zip error: reading",
)
CRC_TABLE = b"".join(
    w.to_bytes(4, "little")
    for w in (
        0,
        0x1DB71064,
        0x3B6E20C8,
        0x26D930AC,
        0x76DC4190,
        0x6B6B51F4,
        0x4DB26158,
        0x5005713C,
        0xEDB88320,
        0xF00F9344,
        0xD6D6A3E8,
        0xCB61B38C,
        0x9B64C2B0,
        0x86D3D2D4,
        0xA00AE278,
        0xBDBDF21C,
    )
)
ZIP_MARKERS = (
    b"zip.c",
    b"miniz",
    b"external/zip",
    b"zip_open",
    b"mz_zip",
    b"tdefl_compress",
    b"tinfl_decompress",
)


def fail(message: str) -> None:
    raise SystemExit(message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def nm(path: Path, *flags: str) -> str:
    # A universal binary would otherwise report only the architecture of this Mac.
    return run(["nm", "-arch", "all", *flags, str(path)])


def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True, errors="replace")


def uuid_of(path: Path) -> str:
    text = run(["dwarfdump", "--uuid", str(path)])
    for token in text.split():
        if token.count("-") == 4 and len(token) == 36:
            return token
    fail(f"no Mach-O UUID in {path}")
    raise AssertionError


def has_dwarf(path: Path) -> bool:
    text = run(["otool", "-l", str(path)])
    return "segname __DWARF" in text or "sectname __debug_info" in text


def zip_hits(data: bytes) -> dict[str, bool]:
    hits = {item.decode(): item in data for item in ZIP_STRINGS}
    hits["crc_table"] = CRC_TABLE in data
    for marker in ZIP_MARKERS:
        hits[marker.decode()] = marker in data
    return hits


def any_zip(hits: dict[str, bool]) -> bool:
    return any(hits.values())


def inspect_hermes_slice(path: Path, expected: dict[str, object], label: str) -> None:
    if not path.is_file():
        fail(f"missing {label}: {path}")
    digest = sha256_file(path)
    if digest != expected["sha256"]:
        fail(f"{label} hash mismatch: {digest}")
    if path.stat().st_size != expected["bytes"]:
        fail(f"{label} size mismatch: {path.stat().st_size}")
    if "uuid" in expected and uuid_of(path) != expected["uuid"]:
        fail(f"{label} UUID mismatch: {uuid_of(path)}")
    if has_dwarf(path):
        fail(f"{label} still has a DWARF segment")
    data = path.read_bytes()
    hits = zip_hits(data)
    if any_zip(hits):
        fail(f"{label} still contains ZIP/miniz markers: {hits}")
    symbols = nm(path)
    if any(token in symbols for token in ("zip_", "mz_", "tdefl", "tinfl", "miniz")):
        fail(f"{label} still has ZIP/miniz symbols")
    debug_map = nm(path, "-pa")
    if "zip.c" in debug_map or "miniz" in debug_map:
        fail(f"{label} debug map still names ZIP/miniz")
    if "dtoa.c" not in debug_map:
        fail(f"{label} debug map lost the dtoa.c control object")
    if b"dtoa.c" not in data:
        fail(f"{label} lost the dtoa.c control string")


def inspect_socketrocket(sdk: Path) -> None:
    pins = PINS["socketRocket"]
    deps = (
        sdk
        / "dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework"
        / "ios-arm64/ReactNativeDependencies.framework/ReactNativeDependencies"
    )
    bundle = deps.parent / "ReactNativeDependencies_SocketRocket.bundle"
    headers = (
        sdk
        / "dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework"
        / "Headers/SocketRocket"
    )
    if sha256_file(deps) != pins["iosArm64DependenciesSha256"]:
        fail("ReactNativeDependencies ios-arm64 hash mismatch")
    if uuid_of(deps) != pins["iosArm64DependenciesUuid"]:
        fail("ReactNativeDependencies ios-arm64 UUID mismatch")
    symbols = run(["nm", str(deps)])
    if "_OBJC_CLASS_$_SRWebSocket" not in symbols:
        fail("ReactNativeDependencies does not contain SRWebSocket")
    if sha256_file(bundle / "Info.plist") != pins["bundleInfoPlistSha256"]:
        fail("SocketRocket bundle Info.plist hash mismatch")
    if sha256_file(bundle / "PrivacyInfo.xcprivacy") != pins["bundlePrivacyInfoSha256"]:
        fail("SocketRocket bundle PrivacyInfo hash mismatch")
    leftover = [path.name for path in bundle.iterdir() if path.name not in {"Info.plist", "PrivacyInfo.xcprivacy"}]
    if leftover:
        fail(f"SocketRocket bundle has unexpected files: {leftover}")
    for name, digest in pins["headers"].items():
        path = headers / name
        if sha256_file(path) != digest:
            fail(f"SocketRocket header hash mismatch: {name}")
        text = path.read_text()
        if "BSD-style license found in the" not in text or "PATENTS file" not in text:
            fail(f"SocketRocket header lost the LICENSE/PATENTS pointer: {name}")
    license_path = ROOT / "evidence/socketrocket-0.7.1-LICENSE.txt"
    patents_path = ROOT / "evidence/socketrocket-0.7.1-PATENTS.txt"
    if sha256_file(license_path) != pins["licenseSha256"]:
        fail("recorded SocketRocket LICENSE hash mismatch")
    if sha256_file(patents_path) != pins["patentsSha256"]:
        fail("recorded SocketRocket PATENTS hash mismatch")
    license_text = license_path.read_text()
    if "Copyright (c) 2016-present, Facebook, Inc. All rights reserved." not in license_text:
        fail("recorded SocketRocket LICENSE lost the Facebook copyright line")
    if "Redistributions in binary form must reproduce the above copyright notice" not in license_text:
        fail("recorded SocketRocket LICENSE lost the binary redistribution condition")
    packaged = APPLE_ROOT / "notices/texts"
    for name in ("LICENSE", "PATENTS"):
        if (packaged / f"socketrocket-0.7.1-{name}.txt").read_bytes() != (
            ROOT / f"evidence/socketrocket-0.7.1-{name}.txt"
        ).read_bytes():
            fail(f"packaged SocketRocket {name} differs from the recorded evidence")
    if not (headers / "SRWebSocket.h").read_bytes().startswith((packaged / "socketrocket-0.7.1-HEADER.txt").read_bytes()):
        fail("packaged SocketRocket header notice differs from the pinned header")


def inspect_shipped_slices(sdk: Path) -> None:
    """Hold the slices that each package copies to the hashes its preflight expects."""
    hermes = {
        "ios-arm64": sdk / "local/hermesvm.xcframework",
        "ios-arm64_x86_64-maccatalyst": sdk / "hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework",
    }
    for target, pins in PINS["shippedSlices"].items():
        roots = {
            "React": sdk / "core/React.xcframework",
            "ReactNativeDependencies": sdk
            / "dependencies/packages/react-native/third-party/ReactNativeDependencies.xcframework",
            "hermesvm": hermes[target],
        }
        for name, digest in pins.items():
            path = roots[name] / target / f"{name}.framework" / name
            if sha256_file(path) != digest:
                fail(f"{target} {name} does not match the recorded slice")
        if "_OBJC_CLASS_$_SRWebSocket" not in nm(roots["ReactNativeDependencies"] / target / "ReactNativeDependencies.framework/ReactNativeDependencies"):
            fail(f"{target} ReactNativeDependencies does not contain SRWebSocket")


def inspect_rebuild(rebuild_root: Path) -> None:
    source = rebuild_root / "scratch/source"
    archive = source / "build_iphoneos/lib/libhermesvm_a.a"
    built = source / "build_iphoneos/lib/hermesvm.framework/hermesvm"
    ninja = source / "build_iphoneos/build.ninja"
    cache = source / "build_iphoneos/CMakeCache.txt"
    if not archive.is_file():
        print("rebuild archive absent; skipped archive ZIP object check")
        return
    pins = PINS["hermes"]
    if sha256_file(archive) != pins["rebuildIphoneosArchiveSha256"]:
        fail("rebuild iphoneos libhermesvm_a.a hash mismatch")
    if sha256_file(built) != pins["localIosArm64"]["sha256"]:
        fail("rebuild iphoneos hermesvm does not match the SDK local slice")
    members = run(["ar", "-t", str(archive)])
    if "zip.c.o" not in members.splitlines():
        fail("rebuild archive lost zip.c.o")
    if "dtoa.c.o" not in members.splitlines():
        fail("rebuild archive lost dtoa.c.o")
    archive_hits = zip_hits(archive.read_bytes())
    if not archive_hits["invalid zip mode"] or not archive_hits["crc_table"]:
        fail("rebuild archive lost ZIP/miniz control strings or CRC table")
    with tempfile.TemporaryDirectory(prefix="apple-audit-zip-") as scratch:
        subprocess.check_call(["ar", "-x", str(archive), "zip.c.o"], cwd=scratch)
        zip_obj = Path(scratch) / "zip.c.o"
        if sha256_file(zip_obj) != pins["rebuildIphoneosZipObjectSha256"]:
            fail("rebuild zip.c.o hash mismatch")
        symbols = run(["nm", str(zip_obj)])
        if "_mz_crc32" not in symbols or "_mz_adler32" not in symbols:
            fail("rebuild zip.c.o lost miniz symbols")
        dwarf = run(["dwarfdump", "--debug-info", str(zip_obj)])
        if "external/zip/src/zip.c" not in dwarf or "DW_AT_low_pc" not in dwarf:
            fail("rebuild zip.c.o DWARF is not a live compile unit")
    if ninja.is_file():
        text = ninja.read_text()
        if "external/zip/zip_obj" not in text:
            fail("iphoneos ninja graph lost zip_obj")
        if "-force_load  lib/libhermesvm_a.a" not in text or "-dead_strip" not in text:
            fail("iphoneos hermesvm link flags lost force_load or dead_strip")
    if cache.is_file() and "HERMES_ALLOW_BOOST_CONTEXT:STRING=0" not in cache.read_text():
        fail("iphoneos rebuild cache is not Boost.Context-disabled")
    for relative, digest in PINS["upstreamSourceSha256"].items():
        path = source / relative
        if path.is_file() and sha256_file(path) != digest:
            fail(f"rebuild source hash mismatch: {relative}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=os.environ.get("DROVER_APPLE_SDK"))
    parser.add_argument("--app", type=Path)
    parser.add_argument("--rebuild-root", type=Path)
    args = parser.parse_args()
    if args.sdk is None:
        fail("pass --sdk or set DROVER_APPLE_SDK")
    sdk = args.sdk
    if not sdk.is_dir():
        fail(f"SDK is missing: {sdk}")

    for name, digest in PINS["archives"].items():
        archive = sdk / name
        if archive.is_file() and sha256_file(archive) != digest:
            fail(f"{name} hash mismatch")

    hermes_license = sdk / "hermes/LICENSE"
    if sha256_file(hermes_license) != PINS["hermes"]["licenseSha256"]:
        fail("pinned Hermes LICENSE hash mismatch")
    if sha256_file(APPLE_ROOT / "notices/texts/zip-UNLICENSE.txt") != PINS["zipUnlicenseSha256"]:
        fail("vendored ZIP Unlicense hash mismatch")

    local = sdk / "local/hermesvm.xcframework/ios-arm64/hermesvm.framework/hermesvm"
    sim = sdk / "local/hermesvm.xcframework/ios-arm64-simulator/hermesvm.framework/hermesvm"
    stock = (
        sdk
        / "hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework"
        / "ios-arm64/hermesvm.framework/hermesvm"
    )
    inspect_hermes_slice(local, PINS["hermes"]["localIosArm64"], "local ios-arm64 hermesvm")
    inspect_hermes_slice(sim, PINS["hermes"]["localIosArm64Simulator"], "local ios-arm64-simulator hermesvm")
    inspect_hermes_slice(stock, PINS["hermes"]["stockIosArm64"], "stock ios-arm64 hermesvm")

    catalyst = (
        sdk
        / "hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework"
        / "ios-arm64_x86_64-maccatalyst/hermesvm.framework/hermesvm"
    )
    inspect_hermes_slice(catalyst, PINS["hermes"]["stockCatalyst"], "stock Catalyst hermesvm")
    if "hoost_make_fcontext" in nm(catalyst):
        fail("stock Catalyst hermesvm exports Boost.Context")
    inspect_shipped_slices(sdk)

    local_symbols = run(["nm", str(local)])
    stock_symbols = run(["nm", str(stock)])
    if "hoost_make_fcontext" in local_symbols:
        fail("local ios-arm64 hermesvm still exports Boost.Context")
    if "hoost_make_fcontext" not in stock_symbols:
        fail("stock ios-arm64 hermesvm lost the Boost.Context control export")

    hermesc = sdk / "hermes/destroot/bin/hermesc"
    if sha256_file(hermesc) != PINS["hermes"]["hermescSha256"]:
        fail("hermesc hash mismatch")
    hermesc_hits = zip_hits(hermesc.read_bytes())
    if not all(hermesc_hits[item.decode()] for item in ZIP_STRINGS) or not hermesc_hits["crc_table"]:
        fail("hermesc positive control lost ZIP/miniz strings or CRC table")
    if "zip.c" not in run(["nm", "-pa", str(hermesc)]):
        fail("hermesc positive control lost the zip.c debug-map object")

    inspect_socketrocket(sdk)

    if args.app is not None:
        app = args.app
        staged_hermes = app / "Frameworks/hermesvm.framework/hermesvm"
        staged_deps = app / "Frameworks/ReactNativeDependencies.framework/ReactNativeDependencies"
        if sha256_file(staged_hermes) != PINS["hermes"]["localIosArm64"]["sha256"]:
            fail("staged hermesvm does not match the SDK local ios-arm64 slice")
        if sha256_file(staged_deps) != PINS["socketRocket"]["iosArm64DependenciesSha256"]:
            fail("staged ReactNativeDependencies does not match the SDK ios-arm64 slice")
        inspect_hermes_slice(staged_hermes, PINS["hermes"]["localIosArm64"], "staged hermesvm")
        notices = (app / "THIRD-PARTY-NOTICES.txt").read_text()
        for name in ("LICENSE", "PATENTS", "HEADER"):
            text = (APPLE_ROOT / f"notices/texts/socketrocket-0.7.1-{name}.txt").read_text().rstrip()
            if text not in notices:
                fail(f"staged notices lack the SocketRocket {name} text; package the app again")
        if "socketrocket-patents-v2" not in notices:
            fail("staged notices lost the open SocketRocket review")

    rebuild_root = args.rebuild_root
    if rebuild_root is None:
        candidate = sdk.parent
        if (candidate / "scratch/source/build_iphoneos/lib/libhermesvm_a.a").is_file():
            rebuild_root = candidate
    if rebuild_root is not None:
        inspect_rebuild(rebuild_root)

    print("Apple Hermes ZIP/miniz markers are absent from the inspected iOS and Catalyst slices.")
    print("SocketRocket 0.7.1 headers match the pinned React Native 0.88.2 Apple SDK.")
    print("The iOS and Catalyst slices match the hashes that distribution preflight expects.")
    print("This check grants no approval.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
