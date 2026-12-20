#!/usr/bin/env python3
"""Signing inputs and final IPA checks for the opt-in React TestFlight build.

gate     lists every open license gate, and with --build every missing build tool
prepare  checks the staging app, profile and identity, then writes entitlements
stamp    records the Xcode and SDK that built the app in its Info.plist
check    verifies a finished IPA: payload, nested signatures, team, entitlements

This command never signs, uploads, or talks to Apple.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import (
    PRODUCTION_APS,
    load_push_config,
    packaged_entitlements_path,
    planned_entitlements,
    project_id_valid,
)
from apple_release import EXECUTABLE, RELEASE_IDENTITY, REQUIRED_FRAMEWORKS, fail, load_plist
from apple_signing import (
    build_gates,
    decode_profile,
    load_tool,
    profile_app_id,
    profile_team,
    require_audited_slices,
    require_identity,
    require_open,
    require_signature,
    review_gates,
    run,
)
from catalyst_release import macho_arches, nested_macho_files, parse_vtool_platform


APP_NAME = "DroverHand.app"
PROFILE_NAME = "embedded.mobileprovision"


def signing_entitlements(profile: dict, *, push: bool) -> dict:
    """Return the only entitlements this profile may sign, or stop."""
    granted = profile["Entitlements"]
    app_id = profile_app_id(profile, identity=RELEASE_IDENTITY, key="application-identifier", platform_name="iOS")
    if "ProvisionedDevices" in profile or profile.get("ProvisionsAllDevices"):
        fail("Provisioning profile must be an App Store Connect profile, not ad hoc or enterprise.")
    if granted.get("get-task-allow") is not False:
        fail("Provisioning profile must not allow get-task-allow.")
    if granted.get("beta-reports-active") is not True:
        fail("Provisioning profile must allow TestFlight (beta-reports-active).")
    if push and granted.get("aps-environment") != PRODUCTION_APS:
        fail("Push is opted in, but the provisioning profile has no production aps-environment.")

    entitlements = {
        "application-identifier": app_id,
        "com.apple.developer.team-identifier": profile_team(profile),
        "keychain-access-groups": [app_id],
        "get-task-allow": False,
        "beta-reports-active": True,
    }
    if push:
        entitlements["aps-environment"] = PRODUCTION_APS
    return entitlements


# App contents


def build_version(binary: Path) -> str:
    return run("vtool", "-show-build", str(binary)).decode()


def inspect_code(app: Path) -> list[Path]:
    """Allow only the app and its three frameworks to hold code. Returns the frameworks."""
    if any(path.is_symlink() for path in app.rglob("*")):
        fail("The iOS app must not contain symbolic links.")
    frameworks = [app / "Frameworks" / name for name in REQUIRED_FRAMEWORKS]
    expected = {app / EXECUTABLE} | {path / path.stem for path in frameworks}
    found = set(nested_macho_files(app))
    if found != expected:
        names = sorted(str(path.relative_to(app)) for path in found ^ expected)
        fail(f"Missing or unexpected code in the iOS app: {', '.join(names)}")
    if set((app / "Frameworks").iterdir()) != set(frameworks):
        fail("The iOS app has unexpected items in Frameworks.")
    for binary in sorted(expected):
        name = binary.relative_to(app)
        if macho_arches(binary) != ["arm64"]:
            fail(f"{name} must contain only arm64.")
        if parse_vtool_platform(build_version(binary)) != "IOS":
            fail(f"{name} is not built for iOS devices.")
    if not os.access(app / EXECUTABLE, os.X_OK):
        fail("The main executable is not executable.")
    for framework in frameworks:
        info = load_plist(framework / "Info.plist")
        if info.get("CFBundleExecutable") != framework.stem or not info.get("CFBundleIdentifier"):
            fail(f"{framework.name} has an incomplete Info.plist.")
    return frameworks


def toolchain_keys(sdk: str, sdk_build: str, xcode: str, host_build: str) -> dict[str, str]:
    """The keys Xcode writes for App Store builds."""
    match = re.search(r"^Xcode (\d+)\.(\d+)(?:\.(\d+))?\s+Build version (\S+)", xcode)
    if not match:
        fail("Could not read the Xcode version.")
    major, minor, patch, xcode_build = match.groups()
    return {
        "BuildMachineOSBuild": host_build,
        "DTCompiler": "com.apple.compilers.llvm.clang.1_0",
        "DTPlatformBuild": sdk_build,
        "DTPlatformName": "iphoneos",
        "DTPlatformVersion": sdk,
        "DTSDKBuild": sdk_build,
        "DTSDKName": f"iphoneos{sdk}",
        "DTXcode": f"{int(major):02d}{minor}{patch or 0}",
        "DTXcodeBuild": xcode_build,
    }


def stamp(app: Path) -> None:
    def read(*command: str) -> str:
        return run(*command).decode().strip()

    sdk = read("xcrun", "--sdk", "iphoneos", "--show-sdk-version")
    if not re.search(rf"^\s*sdk {re.escape(sdk)}\s*$", build_version(app / EXECUTABLE), re.MULTILINE):
        fail("The selected Xcode has a different iOS SDK from the one that built the app.")
    keys = toolchain_keys(
        sdk,
        read("xcrun", "--sdk", "iphoneos", "--show-sdk-build-version"),
        read("xcodebuild", "-version"),
        read("sw_vers", "-buildVersion"),
    )
    path = app / "Info.plist"
    path.write_bytes(plistlib.dumps({**load_plist(path), **keys}, fmt=plistlib.FMT_XML))


def prepare(
    app: Path, *, version: str, build: str, profile_path: Path, identity: str, keychain: Path, entitlements_out: Path
) -> None:
    require_open("TestFlight signing", review_gates())
    load_tool("verify-testflight").inspect_app(app, version=version, build=build, require_unsigned=True)
    inspect_code(app)
    require_audited_slices(app / "Frameworks", "ios-arm64")
    push = load_push_config()
    if load_plist(packaged_entitlements_path(app)) != planned_entitlements(push):
        fail("The packaged entitlements do not match the current push configuration. Package again.")
    profile = decode_profile(profile_path)
    if push.profile_path is not None and push.profile_path.read_bytes() != profile_path.read_bytes():
        fail("The push configuration names a different provisioning profile.")
    entitlements = signing_entitlements(profile, push=push.configured)
    require_identity(identity, keychain, profile, "Apple Distribution")
    entitlements_out.write_bytes(plistlib.dumps(entitlements, fmt=plistlib.FMT_XML))


# Finished IPA


def extract_ipa(ipa: Path, destination: Path) -> Path:
    if not zipfile.is_zipfile(ipa):
        fail(f"Not an IPA: {ipa}")
    with zipfile.ZipFile(ipa) as archive:
        for entry in archive.infolist():
            parts = entry.filename.rstrip("/").split("/")
            if (
                parts[0] != "Payload"
                or (len(parts) > 1 and parts[1] != APP_NAME)
                or any(part in {"", ".", "..", ".DS_Store"} or part.startswith("._") for part in parts)
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                fail(f"Unexpected IPA entry: {entry.filename}")
    run("ditto", "-x", "-k", str(ipa), str(destination))
    return destination / "Payload" / APP_NAME


def check(ipa: Path) -> None:
    require_open("TestFlight distribution", review_gates())
    with tempfile.TemporaryDirectory() as directory:
        app = extract_ipa(ipa, Path(directory))
        if not (app / "Info.plist").is_file():
            fail("The IPA has no DroverHand app.")
        info = load_plist(app / "Info.plist")
        version, build = str(info.get("CFBundleShortVersionString")), str(info.get("CFBundleVersion"))
        if ipa.name != f"drover-ios-{version}-{build}.ipa":
            fail(f"{ipa.name} does not match its app version {version} ({build}).")
        load_tool("verify-testflight").inspect_app(
            app, version=version, build=build, require_unsigned=False, signed=True
        )
        if info.get("DTPlatformName") != "iphoneos" or not info.get("DTSDKName") or not info.get("DTXcode"):
            fail("The app does not record the Xcode and SDK that built it.")
        if list(app.rglob(PROFILE_NAME)) != [app / PROFILE_NAME]:
            fail("The IPA must hold one provisioning profile, at the app root.")
        frameworks = inspect_code(app)

        push = "DroverExpoProjectId" in info
        if push and not project_id_valid(info["DroverExpoProjectId"]):
            fail("DroverExpoProjectId must be an Expo project UUID.")
        profile = decode_profile(app / PROFILE_NAME)
        entitlements = signing_entitlements(profile, push=push)
        run("codesign", "--verify", "--deep", "--strict", str(app))
        for framework in frameworks:
            identifier = load_plist(framework / "Info.plist")["CFBundleIdentifier"]
            require_signature(framework, identifier=identifier, profile=profile, entitlements={})
        require_signature(app, identifier=RELEASE_IDENTITY, profile=profile, entitlements=entitlements)
    print(f"{ipa.name}: {RELEASE_IDENTITY} {version} ({build}), team {profile_team(profile)}, push {'on' if push else 'off'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("gate").add_argument("--build", action="store_true")
    preparing = commands.add_parser("prepare")
    preparing.add_argument("--version", required=True)
    preparing.add_argument("--build", required=True)
    preparing.add_argument("--app", type=Path, required=True)
    preparing.add_argument("--profile", type=Path, required=True)
    preparing.add_argument("--identity", required=True)
    preparing.add_argument("--keychain", type=Path, required=True)
    preparing.add_argument("--entitlements-out", type=Path, required=True)
    commands.add_parser("stamp").add_argument("app", type=Path)
    commands.add_parser("check").add_argument("ipa", type=Path)
    args = parser.parse_args(argv)

    if args.command == "gate":
        require_open("TestFlight distribution", review_gates() + (build_gates() if args.build else []))
    elif args.command == "prepare":
        prepare(
            args.app,
            version=args.version,
            build=args.build,
            profile_path=args.profile,
            identity=args.identity,
            keychain=args.keychain,
            entitlements_out=args.entitlements_out,
        )
    elif args.command == "stamp":
        stamp(args.app)
    else:
        check(args.ipa)
    return 0


if __name__ == "__main__":
    sys.exit(main())
