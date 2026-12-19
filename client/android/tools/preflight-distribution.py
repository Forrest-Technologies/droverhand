#!/usr/bin/env python3
"""Fail-closed distribution preflight for the React Android host.

Unsigned local APK and bundle builds stay available. This command never signs,
uploads, or publishes. It exits non-zero while any pending review remains.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from android_release import NOTICES, fail, read_json, resolve_release_artifacts, sha256_file, verify_hermes_images, verify_public_suffix


def load_verify_release():
    spec = importlib.util.spec_from_file_location("verify_release", Path(__file__).with_name("verify-release.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--aab", type=Path, required=True)
    parser.add_argument("--sbom", type=Path, required=True)
    parser.add_argument("--version-code", required=True)
    parser.add_argument("--version-name", required=True)
    parser.add_argument("--require-unsigned", action="store_true")
    args = parser.parse_args(argv)

    verify = load_verify_release()
    resolve_release_artifacts()
    pending = read_json(NOTICES / "pending-reviews.json")
    if pending.get("grantsApproval") is not False:
        fail("pending-reviews.json must not grant approval.")

    apk_report = verify.inspect_package(
        args.apk,
        version_code=args.version_code,
        version_name=args.version_name,
        require_unsigned=args.require_unsigned,
    )
    aab_report = verify.inspect_package(
        args.aab,
        version_code=args.version_code,
        version_name=args.version_name,
        require_unsigned=args.require_unsigned,
    )
    verify_public_suffix(args.apk)
    verify_public_suffix(args.aab)
    verify_hermes_images(args.apk)
    verify_hermes_images(args.aab)
    verify.inspect_sbom(args.sbom, args.version_name, args.version_code)

    print(f"apkSha256={sha256_file(args.apk)}")
    print(f"aabSha256={sha256_file(args.aab)}")
    print(f"sbomSha256={sha256_file(args.sbom)}")
    print(f"apkUnsigned={apk_report['unsigned']}")
    print(f"aabUnsigned={aab_report['unsigned']}")
    print(f"pendingReviews={len(pending['items'])}")

    if pending["items"]:
        lines = [
            "Distribution preflight failed closed. Pending maintainer reviews remain:",
        ]
        for item in pending["items"]:
            lines.append(f" - {item['id']}: {item['reason']}")
        lines.append("Unsigned local testing is still allowed. This command grants no waiver.")
        fail("\n".join(lines))
    fail("Distribution preflight has no remaining reviews, but this change still grants no publication approval.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
