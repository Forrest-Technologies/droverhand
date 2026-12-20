#!/usr/bin/env python3
"""Fail-closed distribution preflight for the Apple TestFlight candidate.

Unsigned local staging builds stay available. This command never signs,
uploads, or publishes. It ties the notices and the embedded frameworks to the
exact unsigned candidate, then exits non-zero while any review stays open
or while signing and profile gates are still open.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import load_push_config
from apple_release import fail, open_reviews, verify_framework_slices


def load_verify():
    spec = importlib.util.spec_from_file_location(
        "verify_testflight", Path(__file__).with_name("verify-testflight.py")
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--require-unsigned", action="store_true")
    args = parser.parse_args(argv)

    verify = load_verify()
    report = verify.inspect_app(
        args.app,
        version=args.version,
        build=args.build,
        require_unsigned=args.require_unsigned,
    )
    verify_framework_slices(args.app / "Frameworks", "ios-arm64")
    pending = open_reviews("ios")
    push = load_push_config()
    print(f"identity={report['identity']}")
    print(f"unsigned={report['unsigned']}")
    print(f"pendingReviews={len(pending)}")
    print(f"pushConfigured={str(push.configured).lower()}")
    print("signingGate=Apple Distribution certificate and App Store profile for ai.droverhand.client")
    print("keychainGate=signed Release.entitlements with the production Keychain group")
    if push.configured:
        print("pushGate=signed production aps-environment matching the opted-in Expo project UUID")
    else:
        print("pushGate=aps-environment and DroverExpoProjectId stay unset on this unsigned candidate")

    lines = [
        "Distribution preflight failed closed.",
        "Pending maintainer reviews remain:" if pending else "No maintainer review remains open.",
    ]
    for name, missing in pending.items():
        lines.append(f" - {name}. Missing: {'; '.join(missing)}")
    lines.extend(
        [
            "Signing and profile gates remain:",
            " - An Apple Distribution certificate and App Store Connect profile for ai.droverhand.client",
            " - A signed payload that carries Release.entitlements for Keychain migration",
        ]
    )
    if push.configured:
        lines.append(
            " - A signed payload whose profile carries production aps-environment for the opted-in Expo project UUID"
        )
    else:
        lines.append(" - Push Notifications capability only after a later signed build sets DroverExpoProjectId")
    lines.append("Unsigned local staging is still allowed. This command grants no waiver.")
    fail("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
