#!/usr/bin/env python3
"""Inspect a React Android release bundle without installing or publishing it."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


RELEASE_APPLICATION_ID = "ai.droverhand.client"
DEBUG_APPLICATION_ID = "com.forresttechnologies.drover.client.dev"
BUNDLE_ASSET = "base/assets/index.android.bundle"
MANIFEST_ENTRY = "base/manifest/AndroidManifest.xml"


def fail(message: str) -> None:
    raise SystemExit(message)


def sdk_root() -> Path:
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(key)
        if value:
            return Path(value)
    local = Path(__file__).resolve().parents[1] / "local.properties"
    if local.is_file():
        for line in local.read_text().splitlines():
            if line.startswith("sdk.dir="):
                return Path(line.split("=", 1)[1].strip())
    fail("Set ANDROID_HOME to inspect a release bundle.")
    raise AssertionError("unreachable")


def find_aapt2() -> Path:
    build_tools = sdk_root() / "build-tools"
    if not build_tools.is_dir():
        fail("Android SDK build-tools were not found.")
    candidates = sorted(build_tools.glob("*/aapt2"), reverse=True)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    fail("aapt2 was not found in the Android SDK.")
    raise AssertionError("unreachable")


def dump_bundle_manifest(bundle: Path) -> str:
    with tempfile.TemporaryDirectory() as directory:
        extracted = Path(directory) / "AndroidManifest.xml"
        archive_apk = Path(directory) / "manifest.apk"
        with zipfile.ZipFile(bundle) as archive:
            extracted.write_bytes(archive.read(MANIFEST_ENTRY))
        with zipfile.ZipFile(archive_apk, "w") as packed:
            packed.write(extracted, "AndroidManifest.xml")
        result = subprocess.run(
            [str(find_aapt2()), "dump", "xmltree", "--file", "AndroidManifest.xml", str(archive_apk)],
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "aapt2 could not dump the bundle manifest")
    return result.stdout


def manifest_attribute(dump: str, name: str) -> str | None:
    pattern = rf'(?:android:)?{re.escape(name)}(?:\([^)]*\))?="([^"]*)"'
    match = re.search(pattern, dump)
    if match:
        return match.group(1)
    raw = re.search(rf'{re.escape(name)}(?:\([^)]*\))?=[^\n]*Raw: "([^"]*)"', dump)
    if raw:
        return raw.group(1)
    if name == "package":
        package = re.search(r'package="([^"]+)"', dump)
        if package:
            return package.group(1)
    return None


def jarsigner_output(bundle: Path) -> str:
    result = subprocess.run(
        ["jarsigner", "-verify", "-verbose", "-certs", str(bundle)],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"{result.stdout}{result.stderr}"


def is_unsigned(bundle: Path) -> bool:
    output = jarsigner_output(bundle).lower()
    return "jar is unsigned" in output or "no manifest." in output


def debug_certificate(bundle: Path) -> bool:
    output = jarsigner_output(bundle)
    return "CN=Android Debug" in output or "Android Debug" in output


def inspect_bundle(
    bundle: Path,
    *,
    version_code: str | None = None,
    version_name: str | None = None,
    require_unsigned: bool = False,
    require_signed: bool = False,
) -> dict[str, str]:
    if not bundle.is_file():
        fail(f"Release bundle was not found: {bundle}")
    with zipfile.ZipFile(bundle) as archive:
        names = set(archive.namelist())
        if BUNDLE_ASSET not in names:
            fail("Release bundle is missing the embedded index.android.bundle asset.")
        if MANIFEST_ENTRY not in names:
            fail("Release bundle is missing the base manifest.")
        if any(name.endswith(".metro") or "metro-dev" in name.lower() for name in names):
            fail("Release bundle contains Metro development files.")
        signed_entries = [name for name in names if name.startswith("META-INF/") and name.endswith((".SF", ".RSA", ".DSA", ".EC"))]
        if require_unsigned and signed_entries:
            fail("Unsigned release bundle contains JAR signature files.")

    dump = dump_bundle_manifest(bundle)
    application_id = manifest_attribute(dump, "package")
    if application_id != RELEASE_APPLICATION_ID:
        fail(f"Release applicationId must be {RELEASE_APPLICATION_ID}, found {application_id}.")
    if application_id == DEBUG_APPLICATION_ID:
        fail("Release bundle used the debug applicationId.")

    debuggable = manifest_attribute(dump, "debuggable") or "false"
    if debuggable.lower() == "true":
        fail("Release bundle must not be debuggable.")

    cleartext = manifest_attribute(dump, "usesCleartextTraffic")
    if cleartext is not None and cleartext.lower() == "true":
        fail("Release bundle must not allow cleartext traffic.")

    found_code = manifest_attribute(dump, "versionCode")
    found_name = manifest_attribute(dump, "versionName")
    if not found_code or not found_name:
        fail("Release bundle manifest is missing versionCode or versionName.")
    if version_code is not None and found_code != version_code:
        fail(f"Release versionCode must be {version_code}, found {found_code}.")
    if version_name is not None and found_name != version_name:
        fail(f"Release versionName must be {version_name}, found {found_name}.")

    unsigned = is_unsigned(bundle)
    if require_unsigned and not unsigned:
        fail("Expected an unsigned release bundle.")
    if require_signed and unsigned:
        fail("Expected a signed release bundle.")
    if debug_certificate(bundle):
        fail("Release bundle was signed with the debug certificate.")

    return {
        "applicationId": application_id,
        "versionCode": found_code,
        "versionName": found_name,
        "debuggable": debuggable,
        "unsigned": "true" if unsigned else "false",
    }


def inspect_build_config(build_config: Path) -> None:
    text = build_config.read_text()
    expected = {
        "USE_METRO_DEV_SERVER": "false",
        "LIVE_TRANSPORT": "true",
        "FIXTURE_TRANSPORT_ENABLED": "false",
        "APPLICATION_ID": f'"{RELEASE_APPLICATION_ID}"',
        "DEBUG": "false",
    }
    for field, value in expected.items():
        needle = f"{field} = {value}"
        if needle not in text:
            fail(f"Release BuildConfig must set {needle}.")
    if f'APPLICATION_ID = "{DEBUG_APPLICATION_ID}"' in text:
        fail("Release BuildConfig used the debug applicationId.")


def find_release_build_config(app_build: Path) -> Path:
    matches = list(app_build.glob("generated/source/buildConfig/release/**/BuildConfig.java"))
    if not matches:
        fail("Release BuildConfig.java was not generated.")
    return matches[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--version-code")
    parser.add_argument("--version-name")
    parser.add_argument("--require-unsigned", action="store_true")
    parser.add_argument("--require-signed", action="store_true")
    parser.add_argument("--build-config", type=Path)
    parser.add_argument("--app-build", type=Path)
    args = parser.parse_args(argv)

    report = inspect_bundle(
        args.bundle,
        version_code=args.version_code,
        version_name=args.version_name,
        require_unsigned=args.require_unsigned,
        require_signed=args.require_signed,
    )
    build_config = args.build_config
    if build_config is None and args.app_build is not None:
        build_config = find_release_build_config(args.app_build)
    if build_config is not None:
        inspect_build_config(build_config)
        report["liveTransport"] = "true"
        report["metro"] = "false"
        report["fixture"] = "false"
    for key, value in report.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
