#!/usr/bin/env python3
"""Package Android third-party notices and an optional per-release SBOM."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from android_release import (
    NOTICE_ASSET,
    fail,
    load_js_packages,
    render_notices,
    render_sbom,
    resolve_release_artifacts,
    sha256_bytes,
    write_json,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version-name", required=True)
    parser.add_argument("--version-code", required=True)
    parser.add_argument("--js-packages", type=Path, required=True)
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--sbom-out", type=Path)
    args = parser.parse_args(argv)

    artifacts = resolve_release_artifacts()
    js_packages = load_js_packages(args.js_packages)
    notices = render_notices(
        version_name=args.version_name,
        version_code=args.version_code,
        artifacts=artifacts,
        js_packages=js_packages,
    )
    args.assets_dir.mkdir(parents=True, exist_ok=True)
    notice_path = args.assets_dir / NOTICE_ASSET
    notice_path.write_text(notices)
    digest = sha256_bytes(notices.encode("utf-8"))
    print(f"notices={notice_path}")
    print(f"noticesSha256={digest}")

    if args.sbom_out is not None:
        sbom = render_sbom(
            version_name=args.version_name,
            version_code=args.version_code,
            artifacts=artifacts,
            js_packages=js_packages,
            notices_sha256=digest,
        )
        write_json(args.sbom_out, sbom)
        print(f"sbom={args.sbom_out}")
        print(f"sbomSha256={sha256_bytes(args.sbom_out.read_bytes())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
