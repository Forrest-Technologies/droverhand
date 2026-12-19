#!/usr/bin/env python3
"""Package Mac Catalyst third-party notices into the unsigned candidate."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import NOTICE_ASSET, sha256_bytes
from catalyst_release import apple_sdk, fail, package_notices, parse_macos_version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--js-packages", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    args = parser.parse_args(argv)

    parse_macos_version(args.version)
    if not args.app.is_dir():
        fail(f"Missing Catalyst app: {args.app}")
    path = package_notices(
        version=args.version,
        js_packages=args.js_packages,
        app=args.app,
        sdk=apple_sdk(),
    )
    print(f"notices={path}")
    print(f"noticesSha256={sha256_bytes(path.read_bytes())}")
    print(f"noticeAsset={NOTICE_ASSET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
