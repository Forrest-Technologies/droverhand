#!/usr/bin/env python3
"""Fetch the upstream Apple SDK and verify each archive before extraction."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import fail, sha256_file
from apple_signing import framework_pins


MAVEN = "https://repo1.maven.org/maven2/com/facebook"
REACT = f"{MAVEN}/react/react-native-artifacts/0.88.2/react-native-artifacts-0.88.2-reactnative"
ARCHIVES = {
    "core.tar.gz": f"{REACT}-core-release.tar.gz",
    "dependencies.tar.gz": f"{REACT}-dependencies-release.tar.gz",
    "hermes.tar.gz": f"{MAVEN}/hermes/hermes-ios/260318099.0.5/hermes-ios-260318099.0.5-hermes-ios-release.tar.gz",
}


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
    print(f"Pinned Apple SDK is ready in {sdk}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fetch").add_argument("sdk", type=Path)
    fetch(parser.parse_args(argv).sdk)
    return 0


if __name__ == "__main__":
    sys.exit(main())
