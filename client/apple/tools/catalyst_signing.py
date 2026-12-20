#!/usr/bin/env python3
"""Signing inputs and signed app checks for the opt-in Mac Catalyst release.

gate     lists every open license gate, and with --build every missing build tool
prepare  checks the unsigned candidate, profile and identity, then writes entitlements
check    verifies a signed app: payload, nested signatures, team, entitlements

This command never signs, uploads, or talks to Apple.
"""
from __future__ import annotations

import argparse
import plistlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_signing
from apple_release import NOTICES, REQUIRED_FRAMEWORKS, fail, read_json
from apple_signing import (
    decode_profile,
    framework_pins,
    load_tool,
    profile_app_id,
    profile_team,
    require_audited_slices,
    require_identity,
    require_open,
    require_signature,
    run,
)
from catalyst_release import (
    CATALYST_SLICE,
    FORBIDDEN_ENTITLEMENTS,
    MAC_IDENTITY,
    framework_binary,
    inspect_layout,
    load_plist,
    nested_macho_files,
    planned_entitlements,
)


PROFILE_NAME = "embedded.provisionprofile"
SLICE_REVIEW = NOTICES / "catalyst-slice-review.json"
REVIEW_URL_RE = re.compile(r"https://github\.com/Forrest-Technologies/droverhand/(issues|pull)/[0-9]+(#\S+)?")


def review_gates() -> list[str]:
    """The Mac needs its own approvals and its own slice review. An iOS approval opens neither."""
    recorded = read_json(SLICE_REVIEW) if SLICE_REVIEW.is_file() else {}
    review = recorded.get("review")
    gates = apple_signing.review_gates("mac")
    if (
        recorded.get("slice") != CATALYST_SLICE
        or recorded.get("frameworks") != framework_pins()
        or not isinstance(review, str)
        or not REVIEW_URL_RE.fullmatch(review)
    ):
        gates.append(f"{SLICE_REVIEW.name} must link the maintainer review of {CATALYST_SLICE}")
    return gates


def signing_entitlements(profile: dict) -> dict:
    """Return the only entitlements this profile may sign, or stop."""
    app_id = profile_app_id(
        profile, identity=MAC_IDENTITY, key="com.apple.application-identifier", platform_name="OSX"
    )
    if profile.get("ProvisionsAllDevices") is not True or "ProvisionedDevices" in profile:
        fail("Provisioning profile must be a Developer ID profile.")
    if profile["Entitlements"].get("com.apple.security.get-task-allow"):
        fail("Provisioning profile must not allow get-task-allow.")
    entitlements = {
        **planned_entitlements(),
        # macOS matches these two against the embedded profile before it grants the Keychain group.
        "com.apple.application-identifier": app_id,
        "com.apple.developer.team-identifier": profile_team(profile),
        "keychain-access-groups": [app_id],
    }
    if any(key in entitlements for key in FORBIDDEN_ENTITLEMENTS):
        fail("Catalyst entitlements must not weaken the hardened runtime.")
    return entitlements


def inspect_code(app: Path) -> list[Path]:
    """Allow only the app and its three frameworks to hold code. Returns the frameworks."""
    paths = inspect_layout(app)
    if {path.name for path in paths["frameworks"].iterdir()} != set(REQUIRED_FRAMEWORKS):
        fail("The Mac app has unexpected items in Frameworks.")
    frameworks = [paths["frameworks"] / name for name in REQUIRED_FRAMEWORKS]
    expected = {paths["executable"].resolve(), *(framework_binary(path).resolve() for path in frameworks)}
    found = {path.resolve() for path in nested_macho_files(app)}
    if found != expected:
        names = sorted(str(path.relative_to(app.resolve())) for path in found ^ expected)
        fail(f"Missing or unexpected code in the Mac app: {', '.join(names)}")
    return frameworks


def framework_identifier(framework: Path) -> str:
    for relative in ("Resources/Info.plist", "Info.plist"):
        if (framework / relative).is_file():
            return load_plist(framework / relative)["CFBundleIdentifier"]
    fail(f"{framework.name} has no Info.plist.")
    raise AssertionError("unreachable")


def prepare(
    app: Path, *, version: str, planned: Path, profile_path: Path, identity: str, keychain: Path, entitlements_out: Path
) -> None:
    require_open("Mac signing", review_gates())
    load_tool("verify-catalyst").inspect_app(app, version=version, require_unsigned=True, entitlements=planned)
    inspect_code(app)
    require_audited_slices(app / "Contents" / "Frameworks", CATALYST_SLICE)
    profile = decode_profile(profile_path)
    entitlements = signing_entitlements(profile)
    require_identity(identity, keychain, profile, "Developer ID Application")
    entitlements_out.write_bytes(plistlib.dumps(entitlements, fmt=plistlib.FMT_XML))


def check(app: Path, *, version: str) -> None:
    require_open("Mac distribution", review_gates())
    load_tool("verify-catalyst").inspect_app(app, version=version, require_unsigned=False, signed=True)
    embedded = app / "Contents" / PROFILE_NAME
    if list(app.rglob(PROFILE_NAME)) != [embedded]:
        fail("The signed Mac app must hold one provisioning profile, in Contents.")
    frameworks = inspect_code(app)
    profile = decode_profile(embedded)
    entitlements = signing_entitlements(profile)
    run("codesign", "--verify", "--deep", "--strict", str(app))
    for framework in frameworks:
        require_signature(framework, identifier=framework_identifier(framework), profile=profile, entitlements={})
    require_signature(app, identifier=MAC_IDENTITY, profile=profile, entitlements=entitlements)
    print(f"{app.name}: {MAC_IDENTITY} {version}, team {profile_team(profile)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("gate").add_argument("--build", action="store_true")
    preparing = commands.add_parser("prepare")
    preparing.add_argument("--version", required=True)
    preparing.add_argument("--app", type=Path, required=True)
    preparing.add_argument("--planned", type=Path, required=True)
    preparing.add_argument("--profile", type=Path, required=True)
    preparing.add_argument("--identity", required=True)
    preparing.add_argument("--keychain", type=Path, required=True)
    preparing.add_argument("--entitlements-out", type=Path, required=True)
    checking = commands.add_parser("check")
    checking.add_argument("app", type=Path)
    checking.add_argument("--version", required=True)
    args = parser.parse_args(argv)

    if args.command == "gate":
        require_open("Mac distribution", review_gates() + (apple_signing.build_gates() if args.build else []))
    elif args.command == "prepare":
        prepare(
            args.app,
            version=args.version,
            planned=args.planned,
            profile_path=args.profile,
            identity=args.identity,
            keychain=args.keychain,
            entitlements_out=args.entitlements_out,
        )
    else:
        check(args.app, version=args.version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
