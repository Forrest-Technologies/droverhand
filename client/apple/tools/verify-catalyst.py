#!/usr/bin/env python3
"""Inspect an unsigned Mac Catalyst candidate without launching it."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import catalyst_push_config
from apple_release import (
    DISPLAY_NAME,
    EXECUTABLE,
    FORBIDDEN,
    REQUIRED_FRAMEWORKS,
    fail,
    sha256_file,
    verify_packaged_notices,
)
from catalyst_release import (
    ENTITLEMENTS_NAME,
    MAC_IDENTITY,
    MINIMUM_OS_VERSION,
    MINIMUM_SYSTEM_VERSION,
    REQUIRED_USAGE,
    codesign_text,
    desktop_code,
    desktop_section,
    framework_binary,
    inspect_layout,
    load_plist,
    parse_macos_version,
    planned_entitlements,
    require_catalyst_macho,
)


def inspect_app(
    app: Path,
    *,
    version: str,
    require_unsigned: bool,
    entitlements: Path | None = None,
    signed: bool = False,
) -> dict:
    """Inspect the candidate. The signer passes signed=True, then checks the signature itself."""
    parsed = parse_macos_version(version)
    paths = inspect_layout(app)
    info = load_plist(paths["info"])
    push = catalyst_push_config()
    if info.get("DroverExpoProjectId", "") != push.project_id:
        fail("Catalyst Expo project does not match the build configuration.")
    identity = info.get("CFBundleIdentifier")
    if identity != MAC_IDENTITY:
        fail(f"Expected bundle identifier {MAC_IDENTITY}, found {identity}")
    if info.get("CFBundleDisplayName") != DISPLAY_NAME or info.get("CFBundleName") != DISPLAY_NAME:
        fail("Catalyst candidate must use the DroverHand display name")
    if info.get("CFBundleExecutable") != EXECUTABLE:
        fail(f"Expected executable {EXECUTABLE}")
    if info.get("CFBundleShortVersionString") != parsed["shortVersion"]:
        fail(
            "Expected marketing version "
            f"{parsed['shortVersion']}, found {info.get('CFBundleShortVersionString')}"
        )
    if str(info.get("CFBundleVersion")) != parsed["bundleVersion"]:
        fail(f"Expected build {parsed['bundleVersion']}, found {info.get('CFBundleVersion')}")
    if info.get("MinimumOSVersion") != MINIMUM_OS_VERSION:
        fail("Catalyst candidate must keep MinimumOSVersion 17.0")
    if info.get("LSMinimumSystemVersion") != MINIMUM_SYSTEM_VERSION:
        fail("Catalyst candidate must keep LSMinimumSystemVersion 14.0")
    if info.get("LSRequiresIPhoneOS") is not False:
        fail("Catalyst candidate must set LSRequiresIPhoneOS false")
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
    if platforms != ["MacOSX"]:
        fail(f"Catalyst candidate must target MacOSX, found {platforms}")
    if info.get("CFBundleIconFile") not in {"DroverHand", "DroverHand.icns"}:
        fail("Catalyst candidate is missing the Mac icon file name")
    for path, label in (
        (paths["executable"], "executable"),
        (paths["bundle"], "Hermes bundle"),
        (paths["privacy"], "privacy manifest"),
        (paths["notices"], "third-party notices"),
        (paths["icon"], "Mac icon"),
        (paths["pkginfo"], "PkgInfo"),
    ):
        if not path.is_file() or path.stat().st_size == 0:
            fail(f"Missing {label}: {path}")
    privacy_info = load_plist(paths["privacy"])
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
    frameworks = paths["frameworks"]
    for name in REQUIRED_FRAMEWORKS:
        framework = frameworks / name
        if not framework.exists():
            fail(f"Missing embedded framework: {name}")
        require_catalyst_macho(framework_binary(framework))
    require_catalyst_macho(paths["executable"])
    names = {path.name for path in app.rglob("*") if path.is_file()}
    for banned in FORBIDDEN:
        if banned in names:
            fail(f"Managed or signing payload is present: {banned}")
    if "embedded.provisionprofile" in names and not signed:
        fail("The unsigned Catalyst candidate must not carry a provisioning profile")
    if any(name.endswith(".dll") for name in names):
        fail("A .NET assembly is present in the Catalyst candidate")
    if "Drover.Native" in names or "libhostfxr.dylib" in names:
        fail("The Catalyst candidate must not carry the current .NET Mac payload")
    if (app / "Contents" / "PlugIns").exists() or "NSSupportsLiveActivities" in info:
        fail("Mac Catalyst must not package RunWidget")
    heading = f"Application: {MAC_IDENTITY}\nVersion: {parsed['shortVersion']} ({parsed['bundleVersion']})\n"
    if heading not in paths["notices"].read_text(encoding="utf-8"):
        fail("Packaged notices must name the current Mac identity and this version")
    verify_packaged_notices(paths["notices"], "mac")
    desktop_code(app)
    if desktop_section(app).rstrip() not in paths["notices"].read_text(encoding="utf-8"):
        fail("Packaged notices must cover the desktop helper")
    planned_path = entitlements or (app.parent / ENTITLEMENTS_NAME)
    unsigned = False if signed else inspect_unsigned(app, planned_path, require_unsigned=require_unsigned)
    return {
        "identity": identity,
        "version": parsed["version"],
        "shortVersion": parsed["shortVersion"],
        "bundleVersion": parsed["bundleVersion"],
        "unsigned": unsigned,
        "executableSha256": sha256_file(paths["executable"]),
        "bundleSha256": sha256_file(paths["bundle"]),
        "noticesSha256": sha256_file(paths["notices"]),
        "privacySha256": sha256_file(paths["privacy"]),
        "iconSha256": sha256_file(paths["icon"]),
    }


def inspect_unsigned(app: Path, planned_path: Path, *, require_unsigned: bool) -> bool:
    if not planned_path.is_file():
        fail(f"Missing later signing entitlements: {planned_path}")
    planned = load_plist(planned_path)
    expected = planned_entitlements()
    if planned != expected:
        fail(f"Catalyst entitlements must match the planned signing input, found {planned}")
    if "com.apple.security.cs.allow-jit" in planned:
        fail("Catalyst entitlements must not carry the .NET allow-jit assumption")
    if subprocess_entitlements(app):
        fail("Unsigned Catalyst candidate must not embed Keychain or hardened-runtime entitlements")
    detail = codesign_text(app)
    unsigned = (
        "code object is not signed at all" in detail
        or "Signature=adhoc" in detail
        or "linker-signed" in detail
    )
    if require_unsigned and not unsigned:
        fail("Catalyst candidate must stay unsigned")
    if "TeamIdentifier=" in detail and "TeamIdentifier=not set" not in detail:
        fail("Catalyst candidate must not carry a team identifier")
    return unsigned


def subprocess_entitlements(app: Path) -> dict:
    import subprocess

    result = subprocess.run(
        ["codesign", "-d", "--entitlements", ":-", str(app)],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return {}
    try:
        loaded = load_plist_bytes(result.stdout)
    except Exception:
        return {}
    return loaded or {}


def load_plist_bytes(data: bytes) -> dict:
    import plistlib

    return plistlib.loads(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--require-unsigned", action="store_true")
    parser.add_argument("--entitlements", type=Path)
    args = parser.parse_args(argv)
    report = inspect_app(
        args.app,
        version=args.version,
        require_unsigned=args.require_unsigned,
        entitlements=args.entitlements,
    )
    print(
        f"{args.app.name}: {report['identity']} {report['shortVersion']} "
        f"({report['bundleVersion']}), unsigned Catalyst candidate"
    )
    for key in (
        "executableSha256",
        "bundleSha256",
        "noticesSha256",
        "privacySha256",
        "iconSha256",
    ):
        print(f"{key}={report[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
