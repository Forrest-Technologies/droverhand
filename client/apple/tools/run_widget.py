#!/usr/bin/env python3
"""Opt-in RunWidget profile checks for unsigned packaging and later signing.

Default Apple builds stay unchanged. A widget profile is accepted only as an
absolute path. This command never signs, uploads, or talks to Apple.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import extract_profile_plist
from apple_release import DEV_IDENTITY, RELEASE_IDENTITY, fail, load_plist


ENV_PROFILE = "DROVER_APPLE_RUN_WIDGET_PROFILE"
WIDGET_SUFFIX = ".RunWidget"
WIDGET_NAME = "RunWidget"
WIDGET_POINT = "com.apple.widgetkit-extension"


def widget_identity(host: str) -> str:
    return host + WIDGET_SUFFIX


def profile_path_from_env() -> Path | None:
    value = os.environ.get(ENV_PROFILE, "").strip()
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        fail(f"{ENV_PROFILE} must be an absolute path.")
    if not path.is_file():
        fail(f"RunWidget provisioning profile is missing: {path}")
    return path


def _identifier_matches(value: str, identity: str) -> bool:
    return value == identity or value.endswith(f".{identity}")


def validate_widget_profile(path: Path, *, host: str, distribution: bool = False) -> dict:
    """Check a separate RunWidget profile. Distribution adds App Store constraints."""
    profile = extract_profile_plist(path.read_bytes())
    entitlements = profile.get("Entitlements")
    if not isinstance(entitlements, dict):
        fail("RunWidget provisioning profile is missing Entitlements.")
    identity = widget_identity(host)
    identifier = entitlements.get("application-identifier")
    if not isinstance(identifier, str) or not _identifier_matches(identifier, identity):
        fail(f"RunWidget provisioning profile must name the explicit App ID {identity}.")
    if _identifier_matches(identifier, host) and not identifier.endswith(WIDGET_SUFFIX):
        fail("RunWidget provisioning profile must not reuse the host App ID.")
    if host == RELEASE_IDENTITY and (identifier.endswith(".dev") or DEV_IDENTITY in identifier):
        fail("RunWidget provisioning profile must not use the development identity.")
    platforms = profile.get("Platform") or []
    if platforms and "iOS" not in platforms:
        fail("RunWidget provisioning profile must be for iOS.")
    expires = profile.get("ExpirationDate")
    if isinstance(expires, datetime) and expires <= datetime.now(timezone.utc).replace(tzinfo=None):
        fail("RunWidget provisioning profile has expired.")
    if entitlements.get("get-task-allow") is True and (distribution or host == RELEASE_IDENTITY):
        fail("RunWidget provisioning profile must not allow get-task-allow.")
    if distribution:
        if "ProvisionedDevices" in profile or profile.get("ProvisionsAllDevices"):
            fail("RunWidget provisioning profile must be an App Store Connect profile, not ad hoc or enterprise.")
        if entitlements.get("get-task-allow") is not False:
            fail("RunWidget provisioning profile must not allow get-task-allow.")
        if entitlements.get("beta-reports-active") is not True:
            fail("RunWidget provisioning profile must allow TestFlight (beta-reports-active).")
        prefixes = profile.get("ApplicationIdentifierPrefix") or []
        teams = profile.get("TeamIdentifier") or []
        if not isinstance(prefixes, list) or len(prefixes) != 1:
            fail("RunWidget provisioning profile must name exactly one App ID prefix.")
        if not isinstance(teams, list) or len(teams) != 1:
            fail("RunWidget provisioning profile must name exactly one team.")
        if entitlements.get("com.apple.developer.team-identifier") != teams[0]:
            fail("RunWidget provisioning profile entitlements name a different team.")
        if identifier != f"{prefixes[0]}.{identity}":
            fail(f"RunWidget provisioning profile must name the explicit App ID {identity}.")
    return profile


def widget_bundle(app: Path) -> Path:
    if (app / "Contents" / "Info.plist").is_file():
        return app / "Contents" / "PlugIns" / f"{WIDGET_NAME}.appex"
    return app / "PlugIns" / f"{WIDGET_NAME}.appex"


def inspect_widget(app: Path, info: dict, *, host: str, required: bool) -> bool:
    """Return True when a valid widget is packaged. Absent widgets keep the host unchanged."""
    widget = widget_bundle(app)
    present = widget.exists() or "NSSupportsLiveActivities" in info
    if not present:
        if required:
            fail("This payload must include RunWidget.")
        return False
    if info.get("NSSupportsLiveActivities") is not True or not (widget / WIDGET_NAME).is_file():
        fail("A RunWidget payload must include the extension and enable Live Activities.")
    extension = load_plist(widget / "Info.plist")
    if extension.get("CFBundleIdentifier") != widget_identity(host):
        fail("RunWidget must use the host identifier with the .RunWidget suffix.")
    point = (extension.get("NSExtension") or {}).get("NSExtensionPointIdentifier")
    if point != WIDGET_POINT:
        fail("RunWidget must be a WidgetKit extension.")
    for key in ("CFBundleVersion", "CFBundleShortVersionString", "CFBundleSupportedPlatforms"):
        if extension.get(key) != info.get(key):
            fail(f"RunWidget must match the host's {key}")
    return True


def require_matching_teams(app_profile: dict, widget_profile: dict) -> None:
    if app_profile.get("TeamIdentifier") != widget_profile.get("TeamIdentifier"):
        fail("RunWidget and host provisioning profiles belong to different teams.")
    if app_profile.get("ApplicationIdentifierPrefix") != widget_profile.get("ApplicationIdentifierPrefix"):
        fail("RunWidget and host provisioning profiles use different App ID prefixes.")


def widget_entitlements(profile: dict, *, host: str) -> dict:
    identity = widget_identity(host)
    prefix = profile["ApplicationIdentifierPrefix"][0]
    return {
        "application-identifier": f"{prefix}.{identity}",
        "com.apple.developer.team-identifier": profile["TeamIdentifier"][0],
        "get-task-allow": False,
        "beta-reports-active": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--distribution", action="store_true")
    args = parser.parse_args(argv)
    path = args.profile or profile_path_from_env()
    if path is None:
        print("runWidgetProfile=unset")
        return 0
    validate_widget_profile(path, host=args.host, distribution=args.distribution)
    print("runWidgetProfile=set")
    return 0


if __name__ == "__main__":
    sys.exit(main())
