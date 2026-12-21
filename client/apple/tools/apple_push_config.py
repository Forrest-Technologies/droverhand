#!/usr/bin/env python3
"""Opt-in Apple production Expo UUID and profile entitlement configuration.

Default packaging stays unconfigured. A complete production pair writes
DroverExpoProjectId into the staging Info.plist and plans production
aps-environment beside the unsigned app. Partial, mismatched, or credential
input fails closed. This command never signs, uploads, or talks to Apple.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import APPLE_ROOT, RELEASE_IDENTITY, fail, load_plist


PROJECT_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
ENV_PROJECT = "DROVER_APPLE_EXPO_PROJECT_ID"
ENV_APS = "DROVER_APPLE_APS_ENVIRONMENT"
ENV_PROFILE = "DROVER_APPLE_PROVISIONING_PROFILE"
PROPERTIES_NAME = "push.production.properties"
PRODUCTION_APS = "production"
KEYCHAIN_GROUP = f"$(AppIdentifierPrefix){RELEASE_IDENTITY}"
DEV_IDENTITY = "ai.droverhand.client.dev"
COMMITTED_ENTITLEMENTS = APPLE_ROOT / "Release.entitlements"
PROPERTY_KEYS = {
    "expoProjectId": "project_id",
    "apsEnvironment": "aps_environment",
    "provisioningProfile": "profile_path",
}
FORBIDDEN_PROPERTY = re.compile(
    r"(password|secret|token|private|credential|\.p8|\.p12|keyid|issuer)",
    re.IGNORECASE,
)
FORBIDDEN_VALUE = re.compile(
    r"(ExponentPushToken|ExpoPushToken|BEGIN (RSA |EC )?PRIVATE KEY|\.p8\b|\.p12\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PushConfig:
    configured: bool
    project_id: str
    aps_environment: str
    profile_path: Path | None


def properties_path() -> Path:
    return APPLE_ROOT / PROPERTIES_NAME


def project_id_valid(value: str | None) -> bool:
    return isinstance(value, str) and PROJECT_ID_RE.fullmatch(value.strip()) is not None


def _clean(value: str | None) -> str:
    return value.strip() if isinstance(value, str) else ""


def _reject_secret(label: str, value: str) -> None:
    if FORBIDDEN_VALUE.search(value):
        fail(f"{label} must not carry a credential, token, or signing key.")


def read_properties(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    loaded: dict[str, str] = {}
    for number, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            fail(f"{path.name} line {number} must be key=value.")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key not in PROPERTY_KEYS:
            fail(f"{path.name} has an unknown key {key!r}.")
        if FORBIDDEN_PROPERTY.search(key):
            fail(f"{path.name} must not name a credential or signing secret.")
        if key in loaded:
            fail(f"{path.name} repeats {key}.")
        _reject_secret(f"{path.name} {key}", value)
        loaded[key] = value
    return loaded


def _source_value(file_values: dict[str, str], file_key: str, env_name: str) -> str:
    file_value = _clean(file_values.get(file_key))
    env_value = _clean(os.environ.get(env_name))
    if file_value:
        _reject_secret(file_key, file_value)
    if env_value:
        _reject_secret(env_name, env_value)
    if file_value and env_value and file_value != env_value:
        fail(f"{file_key} and {env_name} disagree. Supply one value, or the same value in both.")
    return env_value or file_value


def load_push_config(*, properties: Path | None = None) -> PushConfig:
    path = properties if properties is not None else properties_path()
    file_values = read_properties(path)
    project_id = _source_value(file_values, "expoProjectId", ENV_PROJECT)
    aps_environment = _source_value(file_values, "apsEnvironment", ENV_APS)
    profile_value = _source_value(file_values, "provisioningProfile", ENV_PROFILE)
    return production_config(project_id, aps_environment, profile_value)


def catalyst_push_config() -> PushConfig:
    # The local TestFlight properties may point at an iOS-only profile.
    # Mac signing checks its own Developer ID profile separately.
    return production_config(
        _source_value({}, "expoProjectId", ENV_PROJECT),
        _source_value({}, "apsEnvironment", ENV_APS),
        "",
    )


def production_config(project_id: str, aps_environment: str, profile_value: str) -> PushConfig:
    present = [bool(project_id), bool(aps_environment), bool(profile_value)]
    if not any(present):
        return PushConfig(False, "", "", None)
    if not project_id or not aps_environment:
        fail(
            "Apple production push is opt-in. Supply both the Expo project UUID and "
            "aps-environment=production, or supply neither."
        )
    if not project_id_valid(project_id):
        fail("DroverExpoProjectId must be an Expo project UUID.")
    if aps_environment != PRODUCTION_APS:
        fail("Apple release packaging accepts only aps-environment=production.")
    profile_path = Path(profile_value).expanduser() if profile_value else None
    if profile_path is not None and not profile_path.is_file():
        fail(f"Provisioning profile is missing: {profile_path}")
    config = PushConfig(True, project_id, aps_environment, profile_path)
    if profile_path is not None:
        validate_profile(profile_path, planned_entitlements(config))
    return config


def committed_entitlements() -> dict:
    planned = load_plist(COMMITTED_ENTITLEMENTS)
    groups = planned.get("keychain-access-groups")
    if groups != [KEYCHAIN_GROUP]:
        fail("Release.entitlements must name the production Keychain group for later signing")
    if "aps-environment" in planned:
        fail("Committed Release.entitlements must stay unconfigured for push.")
    extra = set(planned) - {"keychain-access-groups"}
    if extra:
        fail(f"Committed Release.entitlements has unexpected keys: {sorted(extra)}")
    return planned


def planned_entitlements(config: PushConfig) -> dict:
    planned = dict(committed_entitlements())
    if config.configured:
        planned["aps-environment"] = PRODUCTION_APS
    return planned


def extract_profile_plist(data: bytes) -> dict:
    text = data.decode("latin-1")
    start = text.find("<?xml")
    end = text.find("</plist>")
    if start < 0 or end < 0 or end < start:
        fail("Provisioning profile is not a readable Apple profile.")
    xml = text[start : end + len("</plist>")].encode("latin-1")
    try:
        loaded = plistlib.loads(xml)
    except Exception:
        fail("Provisioning profile plist could not be parsed.")
    if not isinstance(loaded, dict):
        fail("Provisioning profile plist must be a dictionary.")
    return loaded


def _identifier_matches(value: str, identity: str) -> bool:
    return value == identity or value.endswith(f".{identity}")


def _keychain_covers(groups: object, identity: str) -> bool:
    if not isinstance(groups, list) or not groups:
        return False
    for group in groups:
        if not isinstance(group, str):
            return False
        if group.endswith(".dev") or DEV_IDENTITY in group:
            return False
        if group in {identity, f"$(AppIdentifierPrefix){identity}"}:
            return True
        if group.endswith(f".{identity}") or group.endswith(".*"):
            prefix = group[: -len(identity) - 1] if group.endswith(f".{identity}") else group[:-2]
            if prefix and "." not in prefix:
                return True
    return False


def validate_profile(path: Path, planned: dict) -> dict:
    profile = extract_profile_plist(path.read_bytes())
    entitlements = profile.get("Entitlements")
    if not isinstance(entitlements, dict):
        fail("Provisioning profile is missing Entitlements.")
    identifier = entitlements.get("application-identifier")
    if not isinstance(identifier, str) or not _identifier_matches(identifier, RELEASE_IDENTITY):
        fail("Provisioning profile must name the production identity ai.droverhand.client.")
    if identifier.endswith(".dev") or DEV_IDENTITY in identifier:
        fail("Provisioning profile must not use the development identity.")
    if entitlements.get("aps-environment") != planned.get("aps-environment"):
        fail("Provisioning profile aps-environment must match the planned production entitlement.")
    if planned.get("aps-environment") != PRODUCTION_APS:
        fail("A provisioning profile is accepted only with planned production push entitlements.")
    if not _keychain_covers(entitlements.get("keychain-access-groups"), RELEASE_IDENTITY):
        fail("Provisioning profile must cover the production Keychain access group.")
    if entitlements.get("get-task-allow") is True:
        fail("Provisioning profile must not allow get-task-allow on a production candidate.")
    prefixes = profile.get("ApplicationIdentifierPrefix") or profile.get("TeamIdentifier") or []
    if prefixes and isinstance(identifier, str) and "." in identifier:
        team = identifier.split(".", 1)[0]
        allowed = {item for item in prefixes if isinstance(item, str)}
        if allowed and team not in allowed:
            fail("Provisioning profile team prefix does not match the application identifier.")
    return entitlements


def apply_info_plist(info: dict, config: PushConfig) -> dict:
    updated = dict(info)
    if config.configured:
        updated["DroverExpoProjectId"] = config.project_id
    elif updated.get("DroverExpoProjectId"):
        fail("Unconfigured packaging must not carry DroverExpoProjectId.")
    return updated


def write_entitlements(path: Path, config: PushConfig) -> None:
    planned = planned_entitlements(config)
    path.write_bytes(plistlib.dumps(planned, fmt=plistlib.FMT_XML))


def inspect_packaged_push(info: dict, entitlements: dict, config: PushConfig) -> None:
    project_id = info.get("DroverExpoProjectId")
    if config.configured:
        if project_id != config.project_id:
            fail("Packaged DroverExpoProjectId must match the opted-in Expo project UUID.")
        if entitlements.get("aps-environment") != PRODUCTION_APS:
            fail("Opted-in packaging must plan aps-environment=production for later signing.")
        if entitlements.get("keychain-access-groups") != [KEYCHAIN_GROUP]:
            fail("Release.entitlements must name the production Keychain group for later signing")
        if config.profile_path is not None:
            validate_profile(config.profile_path, entitlements)
        return
    if project_id:
        fail("The staging candidate leaves Expo push unconfigured")
    if "aps-environment" in entitlements:
        fail("The unsigned candidate must not claim a push environment")
    if entitlements.get("keychain-access-groups") != [KEYCHAIN_GROUP]:
        fail("Release.entitlements must name the production Keychain group for later signing")


def packaged_entitlements_path(app: Path) -> Path:
    generated = app.parent / "Release.entitlements"
    if generated.is_file():
        return generated
    return COMMITTED_ENTITLEMENTS


def apply_packaging(info_plist: Path, entitlements_out: Path, config: PushConfig | None = None) -> PushConfig:
    loaded = config if config is not None else load_push_config()
    info = load_plist(info_plist)
    info_plist.write_bytes(plistlib.dumps(apply_info_plist(info, loaded), fmt=plistlib.FMT_XML))
    write_entitlements(entitlements_out, loaded)
    inspect_packaged_push(load_plist(info_plist), load_plist(entitlements_out), loaded)
    return loaded


def report(config: PushConfig) -> None:
    print(f"pushConfigured={str(config.configured).lower()}")
    print(f"expoProjectId={'set' if config.project_id else 'unset'}")
    print(f"apsEnvironment={config.aps_environment or 'unset'}")
    print(f"provisioningProfile={'set' if config.profile_path else 'unset'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--info-plist", type=Path)
    parser.add_argument("--entitlements-out", type=Path)
    args = parser.parse_args(argv)
    config = load_push_config()
    if args.apply:
        if args.info_plist is None or args.entitlements_out is None:
            fail("Apply requires --info-plist and --entitlements-out.")
        apply_packaging(args.info_plist, args.entitlements_out, config)
    report(config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
