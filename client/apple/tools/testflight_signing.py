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
from run_widget import (
    inspect_widget,
    profile_path_from_env,
    require_matching_teams,
    validate_widget_profile,
    widget_bundle,
    widget_entitlements,
    widget_identity,
)
from catalyst_release import macho_arches, nested_macho_files, parse_vtool_platform


APP_NAME = "DroverHand.app"
PROFILE_NAME = "embedded.mobileprovision"


NOTICE_ID = RELEASE_IDENTITY + ".NotificationService"
NOTICE = Path("PlugIns/NotificationService.appex")


def signing_entitlements(profile: dict, *, push: bool, identity: str = RELEASE_IDENTITY) -> dict:
    """Return the only entitlements this profile may sign, or stop."""
    granted = profile["Entitlements"]
    app_id = profile_app_id(profile, identity=identity, key="application-identifier", platform_name="iOS")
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


def notification_entitlements(profile: dict, host: dict) -> dict:
    require_matching_teams(host, profile)
    entitlements = signing_entitlements(profile, push=False, identity=NOTICE_ID)
    group = host["Entitlements"]["application-identifier"]
    groups = profile["Entitlements"]["keychain-access-groups"]
    if group not in groups and f"{host['ApplicationIdentifierPrefix'][0]}.*" not in groups:
        fail("The notification service requires the host Keychain group.")
    entitlements["keychain-access-groups"] = [group]
    return entitlements


# App contents


def build_version(binary: Path) -> str:
    return run("vtool", "-show-build", str(binary)).decode()


def inspect_code(app: Path) -> tuple[list[Path], Path | None]:
    """Allow the app, its three frameworks, and optional extensions. Returns frameworks and widget."""
    if any(path.is_symlink() for path in app.rglob("*")):
        fail("The iOS app must not contain symbolic links.")
    frameworks = [app / "Frameworks" / name for name in REQUIRED_FRAMEWORKS]
    info = load_plist(app / "Info.plist")
    widget = widget_bundle(app) if inspect_widget(app, info, host=RELEASE_IDENTITY, required=False) else None
    expected = {app / EXECUTABLE} | {path / path.stem for path in frameworks}
    if widget is not None:
        expected.add(widget / "RunWidget")
    plugins = app / "PlugIns"
    extensions = {widget} if widget else set()
    notice = app / NOTICE
    if notice.is_dir():
        bundle = load_plist(notice / "Info.plist")
        if (bundle.get("CFBundleIdentifier") != NOTICE_ID or bundle.get("CFBundleExecutable") != "NotificationService"
                or bundle.get("CFBundlePackageType") != "XPC!"
                or any(bundle.get(k) != info[k] for k in ("CFBundleVersion", "CFBundleShortVersionString"))
                or bundle.get("NSExtension") != {"NSExtensionPointIdentifier": "com.apple.usernotifications.service",
                                                 "NSExtensionPrincipalClass": "DroverNotificationService"}
                or not os.access(notice / "NotificationService", os.X_OK)):
            fail("Invalid notification service extension.")
        expected.add(notice / "NotificationService")
        extensions.add(notice)
    if plugins.exists() and (not extensions or set(plugins.iterdir()) != extensions):
        fail("The iOS app has unexpected items in PlugIns.")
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
        platform = parse_vtool_platform(build_version(binary))
        if binary.parent in extensions:
            if platform not in {"IOS", "IOSEXTENSION"}:
                fail(f"{name} is not built for iOS devices.")
        elif platform != "IOS":
            fail(f"{name} is not built for iOS devices.")
    if not os.access(app / EXECUTABLE, os.X_OK):
        fail("The main executable is not executable.")
    if widget is not None and not os.access(widget / "RunWidget", os.X_OK):
        fail("The RunWidget executable is not executable.")
    for framework in frameworks:
        framework_info = load_plist(framework / "Info.plist")
        if framework_info.get("CFBundleExecutable") != framework.stem or not framework_info.get("CFBundleIdentifier"):
            fail(f"{framework.name} has an incomplete Info.plist.")
    return frameworks, widget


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
    for extension in (widget_bundle(app), app / NOTICE):
        if extension.is_dir():
            path = extension / "Info.plist"
            path.write_bytes(plistlib.dumps({**load_plist(path), **keys}, fmt=plistlib.FMT_XML))


def prepare(
    app: Path,
    *,
    version: str,
    build: str,
    profile_path: Path,
    identity: str,
    keychain: Path,
    entitlements_out: Path,
    widget_entitlements_out: Path | None = None,
) -> None:
    require_open("TestFlight signing", review_gates())
    load_tool("verify-testflight").inspect_app(app, version=version, build=build, require_unsigned=True)
    _frameworks, widget = inspect_code(app)
    require_audited_slices(app / "Frameworks", "ios-arm64")
    push = load_push_config()
    if load_plist(packaged_entitlements_path(app)) != planned_entitlements(push):
        fail("The packaged entitlements do not match the current push configuration. Package again.")
    profile = decode_profile(profile_path)
    if push.profile_path is not None and push.profile_path.read_bytes() != profile_path.read_bytes():
        fail("The push configuration names a different provisioning profile.")
    entitlements = signing_entitlements(profile, push=push.configured)
    require_identity(identity, keychain, profile, "Apple Distribution")
    notice_path = os.environ.get("DROVER_APPLE_NOTIFICATION_PROFILE")
    if bool(notice_path) != (app / NOTICE).is_dir():
        fail("Package the notification service and supply DROVER_APPLE_NOTIFICATION_PROFILE together.")
    if notice_path:
        notice = decode_profile(Path(notice_path))
        require_identity(identity, keychain, notice, "Apple Distribution")
        entitlements_out.with_name("notification.plist").write_bytes(plistlib.dumps(notification_entitlements(notice, profile)))
    widget_profile_path = profile_path_from_env()
    if widget is None:
        if widget_profile_path is not None:
            fail("A RunWidget profile was supplied, but the staging app has no RunWidget.")
        if widget_entitlements_out is not None:
            fail("Widget entitlements were requested for an app without RunWidget.")
    else:
        if widget_profile_path is None:
            fail("Signing RunWidget requires DROVER_APPLE_RUN_WIDGET_PROFILE.")
        widget_profile = validate_widget_profile(widget_profile_path, host=RELEASE_IDENTITY, distribution=True)
        require_matching_teams(profile, widget_profile)
        require_identity(identity, keychain, widget_profile, "Apple Distribution")
        if widget_entitlements_out is None:
            fail("Signing RunWidget requires a widget entitlements output path.")
        widget_entitlements_out.write_bytes(
            plistlib.dumps(widget_entitlements(widget_profile, host=RELEASE_IDENTITY), fmt=plistlib.FMT_XML)
        )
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
        if not (app / PROFILE_NAME).is_file():
            fail("The IPA must hold one provisioning profile, at the app root.")
        frameworks, widget = inspect_code(app)

        push = "DroverExpoProjectId" in info
        if push and not project_id_valid(info["DroverExpoProjectId"]):
            fail("DroverExpoProjectId must be an Expo project UUID.")
        profile = decode_profile(app / PROFILE_NAME)
        expected_profiles = [app / PROFILE_NAME]
        if (app / NOTICE).is_dir():
            path = app / NOTICE / PROFILE_NAME
            expected_profiles.append(path)
            service = decode_profile(path)
            require_signature(app / NOTICE, identifier=NOTICE_ID, profile=service,
                              entitlements=notification_entitlements(service, profile))
        widget_profile = None
        if widget is not None:
            widget_profile_path = widget / PROFILE_NAME
            expected_profiles.append(widget_profile_path)
            if not widget_profile_path.is_file():
                fail("The signed RunWidget must embed its own provisioning profile.")
            widget_profile = decode_profile(widget_profile_path)
            validate_widget_profile(widget_profile_path, host=RELEASE_IDENTITY, distribution=True)
            require_matching_teams(profile, widget_profile)
        if sorted(app.rglob(PROFILE_NAME)) != sorted(expected_profiles):
            fail("The IPA must hold one provisioning profile at the app root, and one in RunWidget when that extension is packaged.")
        entitlements = signing_entitlements(profile, push=push)
        run("codesign", "--verify", "--deep", "--strict", str(app))
        for framework in frameworks:
            identifier = load_plist(framework / "Info.plist")["CFBundleIdentifier"]
            require_signature(framework, identifier=identifier, profile=profile, entitlements={})
        if widget is not None and widget_profile is not None:
            require_signature(
                widget,
                identifier=widget_identity(RELEASE_IDENTITY),
                profile=widget_profile,
                entitlements=widget_entitlements(widget_profile, host=RELEASE_IDENTITY),
            )
        require_signature(app, identifier=RELEASE_IDENTITY, profile=profile, entitlements=entitlements)
    widget_state = "on" if widget is not None else "off"
    print(
        f"{ipa.name}: {RELEASE_IDENTITY} {version} ({build}), team {profile_team(profile)}, "
        f"push {'on' if push else 'off'}, widget {widget_state}"
    )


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
    preparing.add_argument("--widget-entitlements-out", type=Path)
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
            widget_entitlements_out=args.widget_entitlements_out,
        )
    elif args.command == "stamp":
        stamp(args.app)
    else:
        check(args.ipa)
    return 0


if __name__ == "__main__":
    sys.exit(main())
