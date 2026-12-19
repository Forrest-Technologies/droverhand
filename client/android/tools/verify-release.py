#!/usr/bin/env python3
"""Inspect a React Android release APK or bundle without installing or publishing it."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import android_push_config


RELEASE_APPLICATION_ID = "ai.droverhand.client"
DEBUG_APPLICATION_ID = "com.forresttechnologies.drover.client.dev"
BUNDLE_ASSET = "base/assets/index.android.bundle"
BUNDLE_NOTICE = "base/assets/THIRD-PARTY-NOTICES.txt"
BUNDLE_MANIFEST = "base/manifest/AndroidManifest.xml"
APK_ASSET = "assets/index.android.bundle"
APK_NOTICE = "assets/THIRD-PARTY-NOTICES.txt"
APK_MANIFEST = "AndroidManifest.xml"
NOTICE_MARKERS = (
    "Additional Grant of Patent Rights Version 2",
    "Mozilla Public License, v. 2.0",
    "Boost Software License 1.0",
    "libjpeg-turbo 2.1.5.1",
)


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


def dump_manifest(package: Path, manifest_entry: str) -> str:
    with tempfile.TemporaryDirectory() as directory:
        extracted = Path(directory) / "AndroidManifest.xml"
        archive_apk = Path(directory) / "manifest.apk"
        with zipfile.ZipFile(package) as archive:
            extracted.write_bytes(archive.read(manifest_entry))
        with zipfile.ZipFile(archive_apk, "w") as packed:
            packed.write(extracted, "AndroidManifest.xml")
        result = subprocess.run(
            [str(find_aapt2()), "dump", "xmltree", "--file", "AndroidManifest.xml", str(archive_apk)],
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "aapt2 could not dump the package manifest")
    return result.stdout


def manifest_attribute(dump: str, name: str) -> str | None:
    pattern = rf'(?:android:)?{re.escape(name)}(?:\([^)]*\))?="([^"]*)"'
    match = re.search(pattern, dump)
    if match:
        return match.group(1)
    raw = re.search(rf'{re.escape(name)}(?:\([^)]*\))?=[^\n]*Raw: "([^"]*)"', dump)
    if raw:
        return raw.group(1)
    unquoted = re.search(rf'(?:android:)?{re.escape(name)}(?:\([^)]*\))?=([^\s"]+)', dump)
    if unquoted:
        return unquoted.group(1)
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


def inspect_notices(archive: zipfile.ZipFile, entry: str, package_name: str) -> str:
    names = set(archive.namelist())
    if entry not in names:
        fail(f"{package_name} is missing packaged third-party notices at {entry}.")
    text = archive.read(entry).decode("utf-8")
    for marker in NOTICE_MARKERS:
        if marker not in text:
            fail(f"{package_name} notices are missing {marker!r}.")
    if "This file grants no license approval" not in text:
        fail(f"{package_name} notices must state that they grant no license approval.")
    return text


def inspect_package(
    package: Path,
    *,
    version_code: str | None = None,
    version_name: str | None = None,
    require_unsigned: bool = False,
    require_signed: bool = False,
) -> dict[str, str]:
    if not package.is_file():
        fail(f"Release package was not found: {package}")
    bundle = package.suffix == ".aab"
    asset = BUNDLE_ASSET if bundle else APK_ASSET
    notice = BUNDLE_NOTICE if bundle else APK_NOTICE
    manifest = BUNDLE_MANIFEST if bundle else APK_MANIFEST
    kind = "bundle" if bundle else "APK"
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        if asset not in names:
            fail(f"Release {kind} is missing the embedded index.android.bundle asset.")
        if manifest not in names:
            fail(f"Release {kind} is missing the manifest.")
        if any(name.endswith(".metro") or "metro-dev" in name.lower() for name in names):
            fail(f"Release {kind} contains Metro development files.")
        signed_entries = [name for name in names if name.startswith("META-INF/") and name.endswith((".SF", ".RSA", ".DSA", ".EC"))]
        if require_unsigned and signed_entries:
            fail(f"Unsigned release {kind} contains JAR signature files.")
        notices = inspect_notices(archive, notice, package.name)

    dump = dump_manifest(package, manifest)
    application_id = manifest_attribute(dump, "package")
    if application_id != RELEASE_APPLICATION_ID:
        fail(f"Release applicationId must be {RELEASE_APPLICATION_ID}, found {application_id}.")
    if application_id == DEBUG_APPLICATION_ID:
        fail(f"Release {kind} used the debug applicationId.")

    debuggable = manifest_attribute(dump, "debuggable") or "false"
    if debuggable.lower() == "true":
        fail(f"Release {kind} must not be debuggable.")

    cleartext = manifest_attribute(dump, "usesCleartextTraffic")
    if cleartext is not None and cleartext.lower() == "true":
        fail(f"Release {kind} must not allow cleartext traffic.")

    found_code = manifest_attribute(dump, "versionCode")
    found_name = manifest_attribute(dump, "versionName")
    if not found_code or not found_name:
        fail(f"Release {kind} manifest is missing versionCode or versionName.")
    if version_code is not None and found_code != version_code:
        fail(f"Release versionCode must be {version_code}, found {found_code}.")
    if version_name is not None and found_name != version_name:
        fail(f"Release versionName must be {version_name}, found {found_name}.")
    if f"Version: {found_name} ({found_code})" not in notices:
        fail(f"Release {kind} notices do not match version {found_name} ({found_code}).")

    unsigned = is_unsigned(package)
    if require_unsigned and not unsigned:
        fail(f"Expected an unsigned release {kind}.")
    if require_signed and unsigned:
        fail(f"Expected a signed release {kind}.")
    if debug_certificate(package):
        fail(f"Release {kind} was signed with the debug certificate.")

    return {
        "applicationId": application_id,
        "versionCode": found_code,
        "versionName": found_name,
        "debuggable": debuggable,
        "unsigned": "true" if unsigned else "false",
        "notices": "true",
    }


def inspect_bundle(
    bundle: Path,
    *,
    version_code: str | None = None,
    version_name: str | None = None,
    require_unsigned: bool = False,
    require_signed: bool = False,
) -> dict[str, str]:
    return inspect_package(
        bundle,
        version_code=version_code,
        version_name=version_name,
        require_unsigned=require_unsigned,
        require_signed=require_signed,
    )


def inspect_sbom(sbom: Path, version_name: str, version_code: str) -> None:
    if not sbom.is_file():
        fail(f"Release SBOM was not found: {sbom}")
    import json

    payload = json.loads(sbom.read_text())
    if payload.get("bomFormat") != "CycloneDX":
        fail("Release SBOM must be CycloneDX.")
    component = payload.get("metadata", {}).get("component", {})
    if component.get("name") != RELEASE_APPLICATION_ID:
        fail("Release SBOM application id does not match the Play package.")
    if component.get("version") != version_name:
        fail(f"Release SBOM version must be {version_name}.")
    properties = {item["name"]: item["value"] for item in payload.get("metadata", {}).get("properties", [])}
    if properties.get("drover:versionCode") != str(version_code):
        fail(f"Release SBOM versionCode must be {version_code}.")
    if properties.get("drover:distributionApproved") != "false":
        fail("Release SBOM must not mark distribution as approved.")
    names = {item.get("name") for item in payload.get("components", [])}
    for required in ("react-android", "hermes-android", "okhttp", "bolts-tasks"):
        if required not in names:
            fail(f"Release SBOM is missing {required}.")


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


def inspect_push_build_config(build_config: Path) -> bool:
    """Release push is all-or-nothing. Returns whether the build opted in; never prints a value."""
    text = build_config.read_text()
    fields = dict(re.findall(r'public static final String (PUSH_[A-Z_]+) = "([^"]*)";', text))
    problem = android_push_config.release_build_config_problem(fields)
    if problem is not None:
        fail(problem)
    return any(fields.values())


def find_release_build_config(app_build: Path) -> Path:
    matches = list(app_build.glob("generated/source/buildConfig/release/**/BuildConfig.java"))
    if not matches:
        fail("Release BuildConfig.java was not generated.")
    return matches[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--version-code")
    parser.add_argument("--version-name")
    parser.add_argument("--require-unsigned", action="store_true")
    parser.add_argument("--require-signed", action="store_true")
    parser.add_argument("--require-push", action="store_true")
    parser.add_argument("--build-config", type=Path)
    parser.add_argument("--app-build", type=Path)
    parser.add_argument("--sbom", type=Path)
    args = parser.parse_args(argv)

    report = inspect_package(
        args.package,
        version_code=args.version_code,
        version_name=args.version_name,
        require_unsigned=args.require_unsigned,
        require_signed=args.require_signed,
    )
    if args.sbom is not None:
        inspect_sbom(args.sbom, report["versionName"], report["versionCode"])
        report["sbom"] = "true"
    build_config = args.build_config
    if args.require_push and build_config is None and args.app_build is None:
        fail("--require-push needs --build-config or --app-build.")
    if build_config is None and args.app_build is not None:
        build_config = find_release_build_config(args.app_build)
    if build_config is not None:
        inspect_build_config(build_config)
        push_configured = inspect_push_build_config(build_config)
        if args.require_push and not push_configured:
            fail("The release BuildConfig does not carry a push configuration.")
        report["pushConfigured"] = str(push_configured).lower()
        report["liveTransport"] = "true"
        report["metro"] = "false"
        report["fixture"] = "false"
    for key, value in report.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
