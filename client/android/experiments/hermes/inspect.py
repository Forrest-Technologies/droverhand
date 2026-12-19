#!/usr/bin/env python3
"""Inspect pinned Android Hermes AARs for ZIP/miniz and Boost.Context evidence.

Reads ELF build-ids, loadable sections, symbols, strings, and streamed DWARF.
Does not rebuild Hermes, change Gradle, or grant a license approval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
PREFAB = {
    "arm64-v8a": "android.arm64-v8a",
    "armeabi-v7a": "android.armeabi-v7a",
    "x86": "android.x86",
    "x86_64": "android.x86_64",
}
HOOST = ("hoost_make_fcontext", "hoost_jump_fcontext", "hoost_ontop_fcontext")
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
ZIP_PATH = b"external/zip/src/zip.c"
DTOA_PATH = "external/dtoa/dtoa.c"
BOOST_MARK = "boost_1_86_0"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_ndk_bin() -> Path:
    env_ndk = os.environ.get("ANDROID_NDK") or os.environ.get("ANDROID_NDK_HOME")
    candidates = []
    if env_ndk:
        candidates.append(Path(env_ndk))
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        ndk_root = Path(sdk) / "ndk"
        if ndk_root.is_dir():
            candidates.extend(sorted(ndk_root.iterdir(), reverse=True))
    candidates.append(Path("/opt/homebrew/share/android-commandlinetools/ndk/27.1.12297006"))
    for ndk in candidates:
        prebuilt = ndk / "toolchains/llvm/prebuilt"
        if not prebuilt.is_dir():
            continue
        for host in sorted(prebuilt.iterdir()):
            bindir = host / "bin"
            if (bindir / "llvm-readelf").exists() and (bindir / "llvm-dwarfdump").exists():
                return bindir
    raise SystemExit("missing Android NDK llvm-readelf/llvm-dwarfdump")


def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True, errors="replace")


def build_id(readelf: Path, so: Path) -> str:
    text = run([str(readelf), "-n", str(so)])
    match = re.search(r"Build ID:\s*([0-9a-f]+)", text)
    if not match:
        raise SystemExit(f"no GNU build-id in {so}")
    return match.group(1)


def sections(readelf: Path, so: Path) -> dict[str, dict[str, str]]:
    text = run([str(readelf), "-S", str(so)])
    found = {}
    for line in text.splitlines():
        match = re.search(
            r"\[\s*\d+\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)",
            line,
        )
        if match:
            found[match.group(1)] = {
                "addr": match.group(2),
                "off": match.group(3),
                "size": match.group(4),
            }
    return found


def dynsyms(nm: Path, so: Path) -> str:
    return run([str(nm), "-D", str(so)])


def stream_dwarf_units(dwarfdump: Path, so: Path):
    proc = subprocess.Popen(
        [str(dwarfdump), "--debug-info", str(so)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        errors="replace",
    )
    assert proc.stdout is not None
    buf: list[str] = []
    for line in proc.stdout:
        if "Compile Unit:" in line and buf:
            yield "".join(buf)
            buf = [line]
        else:
            buf.append(line)
    if buf:
        yield "".join(buf)
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"llvm-dwarfdump failed on {so} with {rc}")


def unit_report(block: str) -> dict[str, object]:
    names = re.findall(r'DW_AT_name\s+\("([^"]+)"\)', block)
    sub_names: list[str] = []
    in_subprogram = False
    saw_sub_name = False
    for line in block.splitlines():
        if "DW_TAG_subprogram" in line:
            in_subprogram = True
            saw_sub_name = False
            continue
        if in_subprogram and "DW_TAG_" in line:
            in_subprogram = False
        if in_subprogram and not saw_sub_name:
            match = re.search(r'DW_AT_name\s+\("([^"]+)"\)', line)
            if match:
                sub_names.append(match.group(1))
                saw_sub_name = True
        if "NULL" in line and in_subprogram:
            in_subprogram = False
    return {
        "compileUnit": names[0] if names else "",
        "hasLowPc": "DW_AT_low_pc" in block,
        "hasRanges": "DW_AT_ranges" in block,
        "hasLocation": "DW_AT_location" in block,
        "namedSubprograms": sub_names,
        "producer": next(
            (n for n in re.findall(r'DW_AT_producer\s+\("([^"]+)"\)', block)),
            "",
        ),
        "compDir": next(
            (n for n in re.findall(r'DW_AT_comp_dir\s+\("([^"]+)"\)', block)),
            "",
        ),
    }


def inspect_pair(tools: dict[str, Path], stripped: Path, unstripped: Path) -> dict:
    st_sec = sections(tools["readelf"], stripped)
    un_sec = sections(tools["readelf"], unstripped)
    loadable = (".text", ".rodata", ".data")
    section_match = {
        name: st_sec.get(name) == un_sec.get(name) and name in st_sec for name in loadable
    }
    st_bytes = stripped.read_bytes()
    un_bytes = unstripped.read_bytes()
    dyn = dynsyms(tools["nm"], stripped)
    zip_units = []
    dtoa_units = []
    boost_units = []
    compiler_driver = 0
    for block in stream_dwarf_units(tools["dwarfdump"], unstripped):
        if "CompilerDriver.cpp" in block:
            compiler_driver += 1
        if ZIP_PATH.decode() in block and "DW_TAG_compile_unit" in block:
            zip_units.append(unit_report(block))
        if DTOA_PATH in block and "DW_TAG_compile_unit" in block:
            dtoa_units.append(unit_report(block))
        if BOOST_MARK in block and "DW_TAG_compile_unit" in block:
            boost_units.append(unit_report(block))
    return {
        "strippedSha256": sha256_file(stripped),
        "unstrippedSha256": sha256_file(unstripped),
        "strippedBytes": stripped.stat().st_size,
        "unstrippedBytes": unstripped.stat().st_size,
        "strippedBuildId": build_id(tools["readelf"], stripped),
        "unstrippedBuildId": build_id(tools["readelf"], unstripped),
        "strippedHasDebug": any(name.startswith(".debug") or name == ".symtab" for name in st_sec),
        "unstrippedHasDebug": ".debug_info" in un_sec and ".symtab" in un_sec,
        "loadableSectionsMatch": section_match,
        "hoostExports": {name: name in dyn for name in HOOST},
        "strippedZipStrings": {n.decode(): n in st_bytes for n in ZIP_STRINGS},
        "unstrippedZipStrings": {n.decode(): n in un_bytes for n in ZIP_STRINGS},
        "strippedCrcTable": CRC_TABLE in st_bytes,
        "unstrippedCrcTable": CRC_TABLE in un_bytes,
        "strippedZipPath": ZIP_PATH in st_bytes,
        "unstrippedZipPath": ZIP_PATH in un_bytes,
        "zipCompileUnits": zip_units,
        "dtoaCompileUnits": [
            {
                "compileUnit": u["compileUnit"],
                "hasLowPc": u["hasLowPc"],
                "namedSubprogramCount": len(u["namedSubprograms"]),
            }
            for u in dtoa_units
        ],
        "boostCompileUnitCount": len(boost_units),
        "boostHasLowPc": any(u["hasLowPc"] for u in boost_units),
        "compilerDriverCompileUnits": compiler_driver,
        "strippedTextSize": st_sec.get(".text", {}).get("size"),
        "unstrippedTextSize": un_sec.get(".text", {}).get("size"),
    }


def extract_member(aar: Path, member: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(aar) as archive:
        dest.write_bytes(archive.read(member))
    return dest


def inspect_aar(tools: dict[str, Path], aar: Path, scratch: Path, label: str) -> dict:
    report = {"aar": str(aar), "sha256": sha256_file(aar), "abis": {}}
    for abi in ABIS:
        abi_dir = scratch / label / abi
        if abi_dir.exists():
            shutil.rmtree(abi_dir)
        stripped = extract_member(aar, f"jni/{abi}/libhermesvm.so", abi_dir / "stripped.so")
        unstripped = extract_member(
            aar,
            f"prefab/modules/hermesvm/libs/{PREFAB[abi]}/libhermesvm.so",
            abi_dir / "unstripped.so",
        )
        report["abis"][abi] = inspect_pair(tools, stripped, unstripped)
        shutil.rmtree(abi_dir)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release-aar", required=True)
    parser.add_argument("--debug-aar", required=True)
    parser.add_argument("--scratch", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    bindir = find_ndk_bin()
    tools = {
        "readelf": bindir / "llvm-readelf",
        "nm": bindir / "llvm-nm",
        "dwarfdump": bindir / "llvm-dwarfdump",
    }
    scratch = Path(args.scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    result = {
        "ndkBin": str(bindir),
        "release": inspect_aar(tools, Path(args.release_aar), scratch, "release"),
        "debug": inspect_aar(tools, Path(args.debug_aar), scratch, "debug"),
    }
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"releaseSha256": result["release"]["sha256"], "debugSha256": result["debug"]["sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
