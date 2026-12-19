#!/usr/bin/env python3
"""Package Apple third-party notices into the unsigned staging app."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import NOTICE_ASSET, apple_sdk, fail, load_js_packages, render_notices, require_version, sha256_bytes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--js-packages", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    args = parser.parse_args(argv)

    require_version(args.version, args.build)
    if not args.app.is_dir():
        fail(f"Missing staging app: {args.app}")
    notices = render_notices(
        version=args.version,
        build=args.build,
        js_packages=load_js_packages(args.js_packages),
        sdk=apple_sdk(),
    )
    path = args.app / NOTICE_ASSET
    path.write_text(notices)
    print(f"notices={path}")
    print(f"noticesSha256={sha256_bytes(notices.encode('utf-8'))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
