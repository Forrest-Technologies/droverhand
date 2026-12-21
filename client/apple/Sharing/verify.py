#!/usr/bin/env python3
"""Check Apple sharing packaging without signing or launching."""
from __future__ import annotations

import argparse
import plistlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPLE = HERE.parent
DEV = "ai.droverhand.client.dev"
RELEASE = "ai.droverhand.client"
DEV_GROUP = "group.ai.droverhand.client.dev"
RELEASE_GROUP = "group.ai.droverhand.client"


def fail(message: str) -> None:
    raise SystemExit(message)


def payload_root(app: Path) -> Path:
    if (app / "Contents" / "Info.plist").exists():
        return app / "Contents"
    return app


def codesign_text(path: Path) -> str:
    result = subprocess.run(
        ["codesign", "-dv", "--verbose=2", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"{result.stdout}{result.stderr}"


def unsigned(path: Path) -> bool:
    detail = codesign_text(path)
    return "code object is not signed at all" in detail or "Signature=adhoc" in detail


def team_set(path: Path) -> bool:
    return "TeamIdentifier=not set" not in codesign_text(path) and "code object is not signed at all" not in codesign_text(path)


def load_plist(path: Path) -> dict:
    return plistlib.loads(path.read_bytes())


def verify_source_defaults() -> None:
    for name in ("Simulator.entitlements", "Release.entitlements"):
        text = (APPLE / name).read_text()
        if "application-groups" in text or "group.ai.droverhand" in text:
            fail(f"Default {name} must not claim an App Group")
    for script in ("tools/build.sh", "tools/package-testflight.sh", "tools/package-catalyst.sh"):
        text = (APPLE / script).read_text()
        if "Share.appex" in text or "ShareExtension" in text:
            fail(f"{script} must not package the share extension by default")
        if "application-groups" in text:
            fail(f"{script} must not apply App Group entitlements")
    info = (APPLE / "Info.plist").read_text()
    production = (APPLE / "Info.production.plist").read_text()
    if "com.apple.share-services" in info or "com.apple.share-services" in production:
        fail("Default host Info.plist files must not declare a share extension")
    host = load_plist(HERE / "Sharing.entitlements")
    production_host = load_plist(HERE / "Sharing.production.entitlements")
    extension = load_plist(APPLE / "ShareExtension" / "ShareExtension.entitlements")
    production_extension = load_plist(APPLE / "ShareExtension" / "ShareExtension.production.entitlements")
    if host.get("com.apple.security.application-groups") != [DEV_GROUP]:
        fail("Development sharing entitlements must use the development App Group")
    if extension.get("com.apple.security.application-groups") != [DEV_GROUP]:
        fail("Development extension entitlements must use the development App Group")
    if production_host.get("com.apple.security.application-groups") != [RELEASE_GROUP]:
        fail("Production sharing entitlements must use the production App Group")
    if production_extension.get("com.apple.security.application-groups") != [RELEASE_GROUP]:
        fail("Production extension entitlements must use the production App Group")


def verify_app(app: Path, require_extension: bool, require_unsigned: bool) -> None:
    if not app.is_dir():
        fail(f"Missing app bundle: {app}")
    root = payload_root(app)
    info = load_plist(root / "Info.plist")
    identity = info.get("CFBundleIdentifier")
    if identity not in (DEV, RELEASE):
        fail(f"Unexpected host identifier {identity}")
    names = {path.name for path in app.rglob("*") if path.is_file()}
    if "embedded.mobileprovision" in names:
        fail("Sharing verification refuses a provisioning profile")
    extension = root / "PlugIns" / "Share.appex"
    if not require_extension:
        if extension.exists():
            fail("Default Apple payloads must not include Share.appex")
        return
    if not (extension / "DroverShare").is_file():
        fail("Packaged share extension is missing its executable")
    extension_info = load_plist(extension / "Info.plist")
    if extension_info.get("CFBundleIdentifier") != identity + ".Share":
        fail("Share extension identifier must match the host")
    point = extension_info.get("NSExtension", {}).get("NSExtensionPointIdentifier")
    if point != "com.apple.share-services":
        fail("Share extension must use the system share-services point")
    if extension_info.get("NSExtension", {}).get("NSExtensionPrincipalClass") != "ShareViewController":
        fail("Share extension must use the nonvisual principal class")
    for key in ("CFBundleVersion", "CFBundleShortVersionString"):
        if key in info and extension_info.get(key) != info[key]:
            fail(f"Share extension must match the host's {key}")
    if require_unsigned:
        if team_set(extension) or team_set(app):
            fail("Unsigned sharing verification refuses a team identifier")
        if not unsigned(extension) and "iPhoneSimulator" not in (info.get("CFBundleSupportedPlatforms") or []):
            # Device and Catalyst helpers leave the nested binary unsigned.
            if "code object is not signed at all" not in codesign_text(extension / "DroverShare"):
                fail("Share extension must stay unsigned")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("app", nargs="?")
    parser.add_argument("--require-extension", action="store_true")
    parser.add_argument("--require-unsigned", action="store_true")
    parser.add_argument("--source-defaults", action="store_true")
    args = parser.parse_args()
    verify_source_defaults()
    if args.source_defaults and not args.app:
        print("Default Apple builds stay free of the share extension and App Group entitlements")
        return
    if not args.app:
        fail("Usage: verify.py <app> [--require-extension] [--require-unsigned]")
    verify_app(Path(args.app), args.require_extension, args.require_unsigned)
    print(f"{Path(args.app).name}: sharing payload checks passed")


if __name__ == "__main__":
    main()
