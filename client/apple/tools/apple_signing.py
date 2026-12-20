"""Gates and signature checks shared by the opt-in TestFlight and Mac signers.

Nothing here signs, uploads, or talks to Apple. Every check refuses on doubt.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from xml.parsers.expat import ExpatError

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_release
from apple_release import APPLE_ROOT, codesign_text, fail, open_reviews, sha256_file


FRAMEWORK_PINS = APPLE_ROOT / "frameworks.sha256"
REQUIRED_XCODE = "27.3"
REQUIRED_NODE_MAJOR = "26"
TEAM_RE = re.compile(r"[A-Z0-9]{10}")
IDENTITY_RE = re.compile(r"[0-9A-F]{40}")


def load_tool(name: str):
    """Import a sibling command whose file name has a hyphen."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def run(*command: str, cwd: Path | None = None) -> bytes:
    result = subprocess.run(command, capture_output=True, check=False, cwd=cwd)
    if result.returncode != 0:
        fail(f"{command[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


# Gates


def review_gates(platform: str = "ios") -> list[str]:
    gates = [
        f"Pending maintainer review: {name}. Missing: {'; '.join(missing)}"
        for name, missing in open_reviews(platform).items()
    ]
    if slice_check() is None:
        gates.append("This tree does not check the embedded frameworks against the audited slices yet")
    return gates


def slice_check():
    """The check arrives with the notice reconciliation for #1836. Signing stays closed without it."""
    return getattr(apple_release, "verify_framework_slices", None)


def require_audited_slices(frameworks: Path, target: str) -> None:
    check = slice_check()
    if check is None:
        fail("The audited framework slice check is missing from this tree.")
    check(frameworks, target)


def framework_pins() -> dict[str, str]:
    return {name: digest for digest, name in (line.split() for line in FRAMEWORK_PINS.read_text().splitlines())}


def build_gates() -> list[str]:
    """List what this Mac lacks for a release build. Local unsigned builds do not call this."""
    gates = []
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        gates.append(f"An Apple silicon Mac is required, found {platform.system()} {platform.machine()}")
    xcode = (_output("xcodebuild", "-version").splitlines() or ["none"])[0]
    if xcode != f"Xcode {REQUIRED_XCODE}":
        gates.append(f"Xcode {REQUIRED_XCODE} is required, found {xcode}")
    node = _output("node", "--version") or "none"
    if node.split(".")[0] != f"v{REQUIRED_NODE_MAJOR}":
        gates.append(f"Node.js {REQUIRED_NODE_MAJOR} is required, found {node}")
    sdk = Path(os.environ.get("DROVER_APPLE_SDK") or APPLE_ROOT / ".sdk")
    for name, digest in framework_pins().items():
        archive = sdk / name
        if not archive.is_file():
            gates.append(f"Pinned Apple SDK: {archive} is missing, so its SHA-256 cannot be checked")
        elif sha256_file(archive) != digest:
            gates.append(f"Pinned Apple SDK: {name} does not match frameworks.sha256")
    return gates


def _output(*command: str) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def require_open(what: str, gates: list[str]) -> None:
    if gates:
        fail("\n".join([f"{what} is closed. These gates remain:"] + [f" - {gate}" for gate in gates]))


# Profile and identity


def decode_profile(path: Path) -> dict:
    if not path.is_file():
        fail(f"Provisioning profile is missing: {path}")
    try:
        profile = plistlib.loads(run("security", "cms", "-D", "-i", str(path)))
    except (ValueError, ExpatError):
        fail("Provisioning profile plist could not be parsed.")
    if not isinstance(profile, dict) or not isinstance(profile.get("Entitlements"), dict):
        fail("Provisioning profile is missing Entitlements.")
    return profile


def _only(profile: dict, key: str, label: str) -> str:
    values = profile.get(key)
    if not isinstance(values, list) or len(values) != 1 or not TEAM_RE.fullmatch(str(values[0])):
        fail(f"Provisioning profile must name exactly one {label}.")
    return values[0]


def profile_team(profile: dict) -> str:
    return _only(profile, "TeamIdentifier", "team")


def profile_app_id(profile: dict, *, identity: str, key: str, platform_name: str) -> str:
    """Check what every distribution profile must hold. Returns the prefixed App ID."""
    granted = profile["Entitlements"]
    team = profile_team(profile)
    prefix = _only(profile, "ApplicationIdentifierPrefix", "App ID prefix")
    app_id = f"{prefix}.{identity}"
    if granted.get(key) != app_id:
        fail(f"Provisioning profile must name the explicit App ID {identity}.")
    if granted.get("com.apple.developer.team-identifier") != team:
        fail("Provisioning profile entitlements name a different team.")
    if platform_name not in (profile.get("Platform") or []):
        fail(f"Provisioning profile must be for {platform_name}.")
    expires = profile.get("ExpirationDate")
    if not isinstance(expires, datetime) or expires <= datetime.now(timezone.utc).replace(tzinfo=None):
        fail("Provisioning profile has expired or has no expiration date.")
    groups = granted.get("keychain-access-groups") or []
    if app_id not in groups and f"{prefix}.*" not in groups:
        fail("Provisioning profile must cover the production Keychain access group.")
    return app_id


def require_profile_certificate(fingerprint: str, profile: dict) -> None:
    allowed = {hashlib.sha256(bytes(item)).hexdigest().upper() for item in profile.get("DeveloperCertificates") or []}
    if fingerprint not in allowed:
        fail("The signing certificate is not in the provisioning profile.")


def require_identity(identity: str, keychain: Path, profile: dict, kind: str) -> None:
    if not IDENTITY_RE.fullmatch(identity):
        fail("Pass the signing identity as its 40-character uppercase SHA-1 fingerprint.")
    if not keychain.is_file():
        fail(f"Signing keychain is missing: {keychain}")
    listing = run("security", "find-identity", "-v", "-p", "codesigning", str(keychain)).decode()
    names = re.findall(rf'^\s*\d+\) {identity} "(.*)"\s*$', listing, re.MULTILINE)
    if not names:
        fail("The signing keychain does not hold a valid copy of the identity.")
    if not names[0].startswith(f"{kind}: "):
        fail(f"This signer requires a {kind} identity.")
    if not names[0].endswith(f"({profile_team(profile)})"):
        fail("The signing identity and provisioning profile belong to different teams.")
    # codesign uses the short identity selector. Verify the corresponding SHA-256
    # from the same keychain record against the profile before signing.
    records = run("security", "find-certificate", "-a", "-Z", "-p", str(keychain)).decode()
    matches = re.findall(
        rf"^SHA-256 hash: ([0-9A-F]{{64}})\nSHA-1 hash: {identity}\n-----BEGIN CERTIFICATE-----",
        records, re.MULTILINE,
    )
    if len(matches) != 1:
        fail("Cannot uniquely identify the signing certificate in the keychain.")
    require_profile_certificate(matches[0], profile)


# Finished signature


def signed_entitlements(code: Path) -> dict:
    data = run("codesign", "-d", "--entitlements", "-", "--xml", str(code))
    return plistlib.loads(data) if data.strip() else {}


def require_signature(code: Path, *, identifier: str, profile: dict, entitlements: dict) -> None:
    detail = codesign_text(code).splitlines()
    if f"TeamIdentifier={profile_team(profile)}" not in detail:
        fail(f"{code.name} is not signed by the provisioning profile's team.")
    if f"Identifier={identifier}" not in detail:
        fail(f"{code.name} is not signed as {identifier}.")
    if signed_entitlements(code) != entitlements:
        fail(f"{code.name} has missing or unexpected signing entitlements.")
    with tempfile.TemporaryDirectory() as directory:
        run("codesign", "-d", "--extract-certificates", str(code.resolve()), cwd=Path(directory))
        leaf = Path(directory) / "codesign0"
        if not leaf.is_file():
            fail(f"{code.name} has no signing certificate.")
        require_profile_certificate(hashlib.sha256(leaf.read_bytes()).hexdigest().upper(), profile)
