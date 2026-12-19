#!/usr/bin/env python3
"""Opt-in Android release push configuration.

Default builds stay unconfigured: no Expo project UUID, no Firebase options, and
no push registration. A complete set of five values (the Expo project UUID and
the four Firebase options a manually initialised FirebaseApp needs) turns push
on for the release build type only. Partial, malformed, or mismatched input
fails closed with a message that names the field and never repeats a value.
This command never signs, uploads, or contacts Firebase or Expo. It reads no
google-services.json.

Values come from environment variables or from the untracked
client/android/push.properties file. When both name the same field they must
agree.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path


ANDROID_ROOT = Path(__file__).resolve().parents[1]
PROPERTIES_NAME = "push.properties"
ENV_PREFIX = "DROVER_ANDROID_PUSH_"

# property key -> (environment variable, field name used in messages)
FIELDS = {
    "expoProjectId": (f"{ENV_PREFIX}EXPO_PROJECT_ID", "Expo project UUID"),
    "firebaseAppId": (f"{ENV_PREFIX}FIREBASE_APP_ID", "Firebase application id"),
    "firebaseApiKey": (f"{ENV_PREFIX}FIREBASE_API_KEY", "Firebase API key"),
    "firebaseProjectId": (f"{ENV_PREFIX}FIREBASE_PROJECT_ID", "Firebase project id"),
    "firebaseSenderId": (f"{ENV_PREFIX}FIREBASE_SENDER_ID", "Firebase sender id"),
}

PROJECT_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
APP_ID_RE = re.compile(r"^1:(?P<sender>[0-9]{6,20}):android:[0-9a-f]{8,40}$")
API_KEY_RE = re.compile(r"^AIza[0-9A-Za-z_-]{35}$")
FIREBASE_PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
SENDER_ID_RE = re.compile(r"^[0-9]{6,20}$")
FORBIDDEN_VALUE = re.compile(
    r"(ExponentPushToken|ExpoPushToken|BEGIN (RSA |EC )?PRIVATE KEY|client_email|\.p8\b|\.p12\b)",
    re.IGNORECASE,
)


class PushConfigError(Exception):
    """The supplied push configuration is partial, malformed, or unsafe."""


@dataclass(frozen=True)
class PushConfig:
    configured: bool
    expo_project_id: str = ""
    firebase_app_id: str = ""
    firebase_api_key: str = ""
    firebase_project_id: str = ""
    firebase_sender_id: str = ""

    def gradle_values(self) -> dict[str, str]:
        return {
            "expoProjectId": self.expo_project_id,
            "firebaseAppId": self.firebase_app_id,
            "firebaseApiKey": self.firebase_api_key,
            "firebaseProjectId": self.firebase_project_id,
            "firebaseSenderId": self.firebase_sender_id,
        }


UNCONFIGURED = PushConfig(False)


def properties_path() -> Path:
    return ANDROID_ROOT / PROPERTIES_NAME


def project_id_valid(value: str | None) -> bool:
    return isinstance(value, str) and PROJECT_ID_RE.fullmatch(value.strip()) is not None


def _clean(value: str | None) -> str:
    return value.strip() if isinstance(value, str) else ""


def read_properties(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    loaded: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise PushConfigError(f"{path.name} line {number} must be key=value.")
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in FIELDS:
            raise PushConfigError(f"{path.name} has an unknown key {key!r}.")
        if key in loaded:
            raise PushConfigError(f"{path.name} repeats {key}.")
        loaded[key] = value.strip()
    return loaded


def _source_value(key: str, file_values: dict[str, str], environ: dict[str, str]) -> str:
    env_name, _ = FIELDS[key]
    file_value = _clean(file_values.get(key))
    env_value = _clean(environ.get(env_name))
    if file_value and env_value and file_value != env_value:
        raise PushConfigError(
            f"{key} in {PROPERTIES_NAME} and {env_name} disagree. "
            "Supply one value, or the same value in both."
        )
    return env_value or file_value


def _check_shape(key: str, value: str) -> None:
    _, label = FIELDS[key]
    if FORBIDDEN_VALUE.search(value):
        raise PushConfigError(f"{label} must not carry a credential, token, or signing key.")
    patterns = {
        "expoProjectId": (PROJECT_ID_RE, "must be an Expo project UUID"),
        "firebaseAppId": (APP_ID_RE, "must look like 1:<sender id>:android:<hex>"),
        "firebaseApiKey": (API_KEY_RE, "must be a Firebase Android API key"),
        "firebaseProjectId": (FIREBASE_PROJECT_RE, "must be a Firebase project id"),
        "firebaseSenderId": (SENDER_ID_RE, "must be the numeric Firebase sender id"),
    }
    pattern, requirement = patterns[key]
    if pattern.fullmatch(value) is None:
        raise PushConfigError(f"{label} {requirement}.")


def resolve_push_config(
    *,
    properties: Path | None = None,
    environ: dict[str, str] | None = None,
) -> PushConfig:
    path = properties if properties is not None else properties_path()
    env = dict(os.environ if environ is None else environ)
    file_values = read_properties(path)
    known = {name for name, _ in FIELDS.values()}
    for name in sorted(env):
        if name.startswith(ENV_PREFIX) and name not in known:
            raise PushConfigError(f"{name} is not a push setting. Check the spelling.")
    values = {key: _source_value(key, file_values, env) for key in FIELDS}
    supplied = [key for key, value in values.items() if value]
    if not supplied:
        return UNCONFIGURED
    missing = [FIELDS[key][1] for key, value in values.items() if not value]
    if missing:
        raise PushConfigError(
            "Android release push is opt-in. Supply all five values, or none. Missing: "
            + ", ".join(missing)
            + "."
        )
    for key, value in values.items():
        _check_shape(key, value)
    match = APP_ID_RE.fullmatch(values["firebaseAppId"])
    assert match is not None
    if match.group("sender") != values["firebaseSenderId"]:
        raise PushConfigError("Firebase application id and Firebase sender id name different projects.")
    return PushConfig(
        True,
        expo_project_id=values["expoProjectId"],
        firebase_app_id=values["firebaseAppId"],
        firebase_api_key=values["firebaseApiKey"],
        firebase_project_id=values["firebaseProjectId"],
        firebase_sender_id=values["firebaseSenderId"],
    )


def release_build_config_problem(fields: dict[str, str]) -> str | None:
    """Judge the push fields found in a built release BuildConfig.

    Returns a reason when the fields are neither all empty nor a complete valid
    set. The caller prints it; this function never echoes a value.
    """
    mapping = {
        "PUSH_EXPO_PROJECT_ID": "expoProjectId",
        "PUSH_FIREBASE_APP_ID": "firebaseAppId",
        "PUSH_FIREBASE_API_KEY": "firebaseApiKey",
        "PUSH_FIREBASE_PROJECT_ID": "firebaseProjectId",
        "PUSH_FIREBASE_SENDER_ID": "firebaseSenderId",
    }
    if set(fields) != set(mapping):
        return "Release BuildConfig must declare every PUSH_ field."
    values = {mapping[name]: value for name, value in fields.items()}
    if not any(values.values()):
        return None
    if not all(values.values()):
        return "Release BuildConfig carries a partial push configuration."
    try:
        for key, value in values.items():
            _check_shape(key, value)
    except PushConfigError as error:
        return f"Release BuildConfig push configuration is invalid: {error}"
    match = APP_ID_RE.fullmatch(values["firebaseAppId"])
    if match is None or match.group("sender") != values["firebaseSenderId"]:
        return "Release BuildConfig push configuration names different Firebase projects."
    return None


def report(config: PushConfig) -> str:
    """Status lines that never contain a configured value."""
    return "\n".join(
        [
            f"pushConfigured={str(config.configured).lower()}",
            f"expoProjectId={'set' if config.expo_project_id else 'unset'}",
            f"firebaseApp={'set' if config.firebase_app_id else 'unset'}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gradle",
        action="store_true",
        help="print key=value lines for the Gradle build instead of a status report",
    )
    parser.add_argument(
        "--require-configured",
        action="store_true",
        help="exit nonzero unless a complete push configuration is supplied (internal-test builds)",
    )
    args = parser.parse_args(argv)
    try:
        config = resolve_push_config()
    except PushConfigError as error:
        print(str(error), file=sys.stderr)
        return 1
    if args.require_configured and not config.configured:
        print(
            "Push configuration is required here but none was supplied. Set all five "
            "DROVER_ANDROID_PUSH_* values or fill client/android/push.properties.",
            file=sys.stderr,
        )
        return 1
    if args.gradle:
        lines = [f"configured={str(config.configured).lower()}"]
        if config.configured:
            lines += [f"{key}={value}" for key, value in config.gradle_values().items()]
        print("\n".join(lines))
    else:
        print(report(config))
    return 0


if __name__ == "__main__":
    sys.exit(main())
