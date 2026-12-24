#!/usr/bin/env python3
"""Inspect an unsigned production-identity Apple staging app without launching it."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import inspect_packaged_push, load_push_config, packaged_entitlements_path
from run_widget import inspect_widget, profile_path_from_env
from apple_release import (
    DISPLAY_NAME,
    EXECUTABLE,
    FORBIDDEN,
    NOTICE_ASSET,
    RELEASE_IDENTITY,
    REQUIRED_FRAMEWORKS,
    REQUIRED_USAGE,
    codesign_text,
    fail,
    load_plist,
    require_version,
    sha256_file,
    verify_packaged_notices,
)


def inspect_app(app: Path, *, version: str, build: str, require_unsigned: bool, signed: bool = False) -> dict:
    """Inspect the staging app. The signer passes signed=True, then checks the signature itself."""
    require_version(version, build)
    if not app.is_dir():
        fail(f"Missing app bundle: {app}")
    info = load_plist(app / "Info.plist")
    identity = info.get("CFBundleIdentifier")
    if identity != RELEASE_IDENTITY:
        fail(f"Expected bundle identifier {RELEASE_IDENTITY}, found {identity}")
    if info.get("CFBundleDisplayName") != DISPLAY_NAME or info.get("CFBundleName") != DISPLAY_NAME:
        fail("Production staging app must use the DroverHand display name")
    if info.get("CFBundleExecutable") != EXECUTABLE:
        fail(f"Expected executable {EXECUTABLE}")
    if info.get("CFBundleShortVersionString") != version:
        fail(f"Expected marketing version {version}, found {info.get('CFBundleShortVersionString')}")
    if str(info.get("CFBundleVersion")) != build:
        fail(f"Expected build {build}, found {info.get('CFBundleVersion')}")
    if info.get("UIRequiredDeviceCapabilities") != ["arm64"]:
        fail("UIRequiredDeviceCapabilities must declare arm64 for TestFlight")
    notice = app / "PlugIns/NotificationService.appex"
    if notice.is_dir() and load_plist(notice / "Info.plist").get("UIRequiredDeviceCapabilities") != ["arm64"]:
        fail("Notification service UIRequiredDeviceCapabilities must declare arm64 for TestFlight")
    if info.get("MinimumOSVersion") != "17.0":
        fail("Production staging app must keep MinimumOSVersion 17.0")
    if info.get("ITSAppUsesNonExemptEncryption") is not False:
        fail("ITSAppUsesNonExemptEncryption must stay false")
    ats = info.get("NSAppTransportSecurity") or {}
    if ats.get("NSAllowsArbitraryLoads") is not False:
        fail("Arbitrary network loads must stay disabled")
    for key, value in REQUIRED_USAGE.items():
        if info.get(key) != value:
            fail(f"Missing or changed usage description: {key}")
    if "NSCameraUsageDescription" in info:
        fail("This host does not use the camera; do not add a camera usage key")
    platforms = info.get("CFBundleSupportedPlatforms") or []
    if platforms != ["iPhoneOS"]:
        fail(f"Production staging app must target iPhoneOS, found {platforms}")
    icon_name = ((info.get("CFBundleIcons") or {}).get("CFBundlePrimaryIcon") or {}).get("CFBundleIconName")
    if icon_name != "AppIcon":
        fail("Production staging app is missing the primary AppIcon")
    executable = app / EXECUTABLE
    bundle = app / "main.jsbundle"
    privacy = app / "PrivacyInfo.xcprivacy"
    notices = app / NOTICE_ASSET
    assets = app / "Assets.car"
    for path, label in (
        (executable, "executable"),
        (bundle, "Hermes bundle"),
        (privacy, "privacy manifest"),
        (notices, "third-party notices"),
        (assets, "compiled app icon"),
    ):
        if not path.is_file() or path.stat().st_size == 0:
            fail(f"Missing {label}: {path}")
    privacy_info = load_plist(privacy)
    if privacy_info.get("NSPrivacyTracking") is not False:
        fail("Privacy manifest must not enable tracking")
    accessed = {
        item.get("NSPrivacyAccessedAPIType"): item.get("NSPrivacyAccessedAPITypeReasons")
        for item in privacy_info.get("NSPrivacyAccessedAPITypes") or []
    }
    if accessed.get("NSPrivacyAccessedAPICategoryUserDefaults") != ["CA92.1"]:
        fail("Privacy manifest must declare UserDefaults reason CA92.1")
    if accessed.get("NSPrivacyAccessedAPICategoryFileTimestamp") != ["C617.1"]:
        fail("Privacy manifest must declare FileTimestamp reason C617.1")
    frameworks = app / "Frameworks"
    for name in REQUIRED_FRAMEWORKS:
        framework = frameworks / name
        if not framework.exists():
            fail(f"Missing embedded framework: {name}")
        if not (framework / "PrivacyInfo.xcprivacy").is_file() and name == "React.framework":
            fail("React.framework is missing its privacy manifest")
    names = {path.name for path in app.rglob("*") if path.is_file()}
    for banned in FORBIDDEN:
        if banned in names and not (signed and banned == "embedded.mobileprovision"):
            fail(f"Managed or signing payload is present: {banned}")
    if any(name.endswith(".dll") for name in names):
        fail("A .NET assembly is present in the Apple staging app")
    inspect_widget(app, info, host=RELEASE_IDENTITY, required=False)
    if f"Application: {RELEASE_IDENTITY}\nVersion: {version} ({build})\n" not in notices.read_text(encoding="utf-8"):
        fail("Packaged notices must name the production identity and this version")
    verify_packaged_notices(notices, "ios")
    detail = codesign_text(app)
    unsigned = "code object is not signed at all" in detail
    if require_unsigned and not unsigned:
        fail("Production staging payload must stay unsigned")
    if not signed:
        if "TeamIdentifier=" in detail and "TeamIdentifier=not set" not in detail:
            fail("Production staging payload must not carry a team identifier")
        config = load_push_config()
        planned = load_plist(packaged_entitlements_path(app))
        inspect_packaged_push(info, planned, config)
    return {
        "identity": identity,
        "version": version,
        "build": build,
        "unsigned": unsigned,
        "executableSha256": sha256_file(executable),
        "bundleSha256": sha256_file(bundle),
        "noticesSha256": sha256_file(notices),
        "privacySha256": sha256_file(privacy),
        "assetsSha256": sha256_file(assets),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--require-unsigned", action="store_true")
    args = parser.parse_args(argv)
    report = inspect_app(
        args.app,
        version=args.version,
        build=args.build,
        require_unsigned=args.require_unsigned,
    )
    if args.require_unsigned:
        info = load_plist(args.app / "Info.plist")
        opted_in = profile_path_from_env() is not None
        packaged = inspect_widget(args.app, info, host=RELEASE_IDENTITY, required=opted_in)
        if packaged and not opted_in:
            fail("Default TestFlight packaging must omit RunWidget until a separate profile is supplied")
    print(f"{args.app.name}: {report['identity']} {report['version']} ({report['build']}), unsigned staging payload")
    for key in ("executableSha256", "bundleSha256", "noticesSha256", "privacySha256", "assetsSha256"):
        print(f"{key}={report[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
