#!/usr/bin/env python3
"""Fetch the pinned Apple SDK, or pack the iOS Hermes rebuild that it needs.

fetch        downloads every pinned archive, checks its SHA-256, then unpacks it
pack-hermes  writes the reproducible archive of sdk/local that a maintainer publishes once

Needs no credential. An archive that does not match its committed SHA-256 is never unpacked.
"""
from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import APPLE_ROOT, fail, read_json, sha256_bytes, sha256_file
from apple_signing import framework_pins


MAVEN = "https://repo1.maven.org/maven2/com/facebook"
REACT = f"{MAVEN}/react/react-native-artifacts/0.88.2/react-native-artifacts-0.88.2-reactnative"
ARCHIVES = {
    "core.tar.gz": f"{REACT}-core-release.tar.gz",
    "dependencies.tar.gz": f"{REACT}-dependencies-release.tar.gz",
    "hermes.tar.gz": f"{MAVEN}/hermes/hermes-ios/260318099.0.5/hermes-ios-260318099.0.5-hermes-ios-release.tar.gz",
}
# The audited iOS rebuild without Boost.Context. Nobody else publishes it, and a new build has another hash.
LOCAL_HERMES = "hermesvm-ios-260318099.0.5.tar"
LOCAL_HERMES_URL = (
    f"https://github.com/Forrest-Technologies/droverhand/releases/download/apple-sdk-hermes-260318099.0.5/{LOCAL_HERMES}"
)
LOCAL_HERMES_PIN = APPLE_ROOT / "hermes-ios.sha256"


def local_hermes_pin() -> str:
    digest, name = LOCAL_HERMES_PIN.read_text().split()
    if name != LOCAL_HERMES:
        fail(f"{LOCAL_HERMES_PIN.name} must name {LOCAL_HERMES}.")
    return digest


def download(url: str, path: Path, digest: str) -> None:
    result = subprocess.run(
        ["curl", "--proto", "=https", "--proto-redir", "=https", "--retry", "2", "-fLsS", url, "-o", str(path)],
        check=False,
    )
    if result.returncode != 0:
        fail(f"Could not download {path.name} from {url}")
    if sha256_file(path) != digest:
        path.unlink()
        fail(f"{path.name} does not match its committed SHA-256.")


def unpack(archive: Path, destination: Path) -> None:
    destination.mkdir()
    subprocess.run(["tar", "-xf", str(archive), "-C", str(destination)], check=True)


def fetch(sdk: Path) -> None:
    if sdk.exists():
        fail(f"{sdk} already exists. Choose a new directory.")
    pins = framework_pins()
    if set(pins) != set(ARCHIVES):
        fail("frameworks.sha256 does not match the archives that this tool knows.")
    sdk.mkdir(parents=True)
    for name, url in ARCHIVES.items():
        download(url, sdk / name, pins[name])
        unpack(sdk / name, sdk / name.removesuffix(".tar.gz"))
    download(LOCAL_HERMES_URL, sdk / LOCAL_HERMES, local_hermes_pin())
    unpack(sdk / LOCAL_HERMES, sdk / "local")
    print(f"Pinned Apple SDK is ready in {sdk}")


def hermes_archive(local: Path) -> bytes:
    """The same files always give the same bytes: no dates, owners or local modes."""
    audited = read_json(APPLE_ROOT / "audit" / "pins.json")["shippedSlices"]["ios-arm64"]["hermesvm"]
    framework = local / "hermesvm.xcframework"
    binary = framework / "ios-arm64" / "hermesvm.framework" / "hermesvm"
    if not binary.is_file() or sha256_file(binary) != audited:
        fail("This hermesvm.xcframework is not the audited iOS rebuild.")
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for path in sorted(framework.rglob("*")):
            if path.is_symlink():
                fail(f"Unexpected symbolic link: {path}")
            if path.is_dir() or path.name == ".DS_Store":
                continue
            entry = tarfile.TarInfo(path.relative_to(local).as_posix())
            entry.size = path.stat().st_size
            entry.mode = 0o755 if path.name == "hermesvm" else 0o644
            with path.open("rb") as file:
                archive.addfile(entry, file)
    return output.getvalue()


def pack_hermes(sdk: Path, output: Path) -> None:
    data = hermes_archive(sdk / "local")
    digest = sha256_bytes(data)
    if digest != local_hermes_pin():
        fail(f"The packed archive is {digest}, not the value in {LOCAL_HERMES_PIN.name}.")
    path = output / LOCAL_HERMES
    path.write_bytes(data)
    print(f"{digest}  {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fetch").add_argument("sdk", type=Path)
    packing = commands.add_parser("pack-hermes")
    packing.add_argument("sdk", type=Path)
    packing.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "fetch":
        fetch(args.sdk)
    else:
        pack_hermes(args.sdk, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
