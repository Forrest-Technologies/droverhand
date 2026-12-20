#!/usr/bin/env python3
"""Fail-closed distribution preflight for the Mac Catalyst candidate.

Unsigned local staging builds stay available. This command never signs,
notarizes, uploads, or publishes. It ties the notices and the embedded frameworks
to the exact unsigned candidate, then exits non-zero while any review stays open
or while signing and Keychain gates are still open.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import fail, open_reviews, verify_framework_slices
from catalyst_release import CATALYST_SLICE, MAC_IDENTITY


def load_verify():
    spec = importlib.util.spec_from_file_location(
        "verify_catalyst", Path(__file__).with_name("verify-catalyst.py")
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--require-unsigned", action="store_true")
    parser.add_argument("--entitlements", type=Path)
    args = parser.parse_args(argv)

    verify = load_verify()
    report = verify.inspect_app(
        args.app,
        version=args.version,
        require_unsigned=args.require_unsigned,
        entitlements=args.entitlements,
    )
    verify_framework_slices(args.app / "Contents" / "Frameworks", CATALYST_SLICE)
    pending = open_reviews("mac")
    print(f"identity={report['identity']}")
    print(f"unsigned={report['unsigned']}")
    print(f"pendingReviews={len(pending)}")
    print("signingGate=Developer ID Application identity and the existing Mac notarization secrets")
    print(f"keychainGate=signed Catalyst.entitlements with the {MAC_IDENTITY} Keychain group")
    print("jitGate=Catalyst entitlements must not carry com.apple.security.cs.allow-jit")

    lines = [
        "Distribution preflight failed closed.",
        "Pending maintainer reviews remain:" if pending else "No maintainer review remains open.",
    ]
    for name, missing in pending.items():
        lines.append(f" - {name}. Missing: {'; '.join(missing)}")
    lines.extend(
        [
            "Signing and profile gates remain:",
            " - A Developer ID Application identity and the existing Mac notarization secrets",
            f" - A signed payload that carries Catalyst.entitlements for {MAC_IDENTITY}",
            "Unsigned local staging is still allowed. This command grants no waiver.",
        ]
    )
    fail("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
