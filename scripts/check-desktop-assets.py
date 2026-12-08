#!/usr/bin/env python3
"""Check the desktop release assets and the PE machine type of a published app."""
import hashlib
import re
import struct
import sys
from pathlib import Path

MACHINES = {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64"}
ARCH_MACHINE = {"x64": 0x8664, "arm64": 0xAA64}


def expected_names(version):
    return [
        f"drover-windows-x64-{version}-unsigned.exe",
        f"drover-windows-arm64-{version}-unsigned.exe",
        f"drover-macos-arm64-{version}-unsigned.dmg",
        f"drover-linux-x64-{version}-unsigned.AppImage",
    ]


def pe_machine(path):
    """Return the PE machine type of a file, or raise ValueError if it is not a PE."""
    with open(path, "rb") as handle:
        header = handle.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise ValueError(f"{Path(path).name} is not a PE file (missing MZ header).")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        handle.seek(offset)
        signature = handle.read(6)
    if len(signature) < 6 or signature[:4] != b"PE\0\0":
        raise ValueError(f"{Path(path).name} is not a PE file (missing PE signature).")
    return struct.unpack_from("<H", signature, 4)[0]


def check_publish_machine(directory, architecture):
    if architecture not in ARCH_MACHINE:
        raise ValueError(f"Architecture must be one of {sorted(ARCH_MACHINE)}.")
    app = Path(directory) / "Drover.Native.exe"
    if not app.is_file():
        raise ValueError(f"{app} does not exist.")
    machine = pe_machine(app)
    if machine != ARCH_MACHINE[architecture]:
        actual = MACHINES.get(machine, hex(machine))
        raise ValueError(f"Drover.Native.exe is {actual} (0x{machine:x}) but {architecture} was required.")
    return machine


def check_assets(directory, version, partial=False):
    root = Path(directory)
    if not root.is_dir():
        raise ValueError(f"{directory} is not a directory.")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-preview\.[0-9]+)?", version):
        raise ValueError("Version must have the form 1.2.3 or 1.2.3-preview.1.")
    names = expected_names(version)
    wanted = set(names) | {name + ".sha256" for name in names}
    present = {entry.name for entry in root.iterdir()}
    if partial:
        # A failed build leaves its package out. Each file that is present still needs its checksum.
        names = [name for name in names if name in present]
        if not names:
            raise ValueError("No desktop packages were built.")
        lone = sorted(name for name in names if name + ".sha256" not in present)
        lone += sorted(name[:-7] for name in present if name.endswith(".sha256") and name[:-7] not in names)
        if lone:
            raise ValueError("Package and checksum do not come as a pair: " + ", ".join(lone))
    else:
        missing = sorted(wanted - present)
        if missing:
            raise ValueError("Missing files: " + ", ".join(missing))
    extra = sorted(present - wanted)
    if extra:
        raise ValueError("Unexpected files: " + ", ".join(extra))
    rows = []
    for name in names:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"{name} is empty or not a file.")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        recorded = (root / (name + ".sha256")).read_text().strip()
        if recorded != f"{digest}  {name}":
            raise ValueError(f"{name}.sha256 does not match the file. Expected '{digest}  {name}'.")
        machine = None
        if name.endswith(".exe"):
            machine = pe_machine(path)
        rows.append((name, path.stat().st_size, machine))
    return rows


def main(argv):
    if len(argv) == 4 and argv[1] == "--publish-machine":
        try:
            machine = check_publish_machine(argv[2], argv[3])
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(f"Drover.Native.exe is {MACHINES[machine]} (0x{machine:x}), as required.")
        return 0
    partial = "--partial" in argv
    argv = [arg for arg in argv if arg != "--partial"]
    if len(argv) != 3:
        print("usage: check-desktop-assets.py [--partial] <directory> <version>\n"
              "       check-desktop-assets.py --publish-machine <publish-directory> <x64|arm64>", file=sys.stderr)
        return 2
    try:
        rows = check_assets(argv[1], argv[2], partial)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("| File | Size (bytes) |\n| --- | --- |")
    for name, size, _ in rows:
        print(f"| {name} | {size} |")
    for name, _, machine in rows:
        if machine is not None:
            print(f"info: {name} PE machine {MACHINES.get(machine, 'unknown')} (0x{machine:x})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
