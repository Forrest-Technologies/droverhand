"""Shared helpers for the unsigned Apple TestFlight candidate."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import plistlib
import re
import subprocess
from pathlib import Path


APPLE_ROOT = Path(__file__).resolve().parents[1]
CLIENT_ROOT = APPLE_ROOT.parent
REPO_ROOT = CLIENT_ROOT.parent
NOTICES = APPLE_ROOT / "notices"
sys.path.insert(0, str(CLIENT_ROOT / "audit"))
import native_notices
import npm_notices
import preview_approvals

NOTICE_ASSET = "THIRD-PARTY-NOTICES.txt"
DEV_IDENTITY = "ai.droverhand.client.dev"
RELEASE_IDENTITY = "ai.droverhand.client"
DISPLAY_NAME = "DroverHand"
EXECUTABLE = "DroverHand"
VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){1,3}$")
BUILD_RE = re.compile(r"^[1-9][0-9]*$")
FORBIDDEN = (
    "libcoreclr.dylib",
    "libxamarin-dotnet-coreclr.dylib",
    "Microsoft.iOS.dll",
    "embedded.mobileprovision",
)
REQUIRED_FRAMEWORKS = (
    "React.framework",
    "ReactNativeDependencies.framework",
    "hermesvm.framework",
)
REQUIRED_USAGE = {
    "NSMicrophoneUsageDescription": "Use the microphone to talk to a bot on a call.",
    "NSLocalNetworkUsageDescription": "Connect to the DroverHand server you choose on your network.",
}
VENDORED_TEXTS = (
    ("Hermes 260318099.0.5", "texts/mit-hermes.txt"),
    ("React Native 0.88.2", "texts/mit-react-native.txt"),
    ("Yoga in React Native 0.88.2", "texts/mit-yoga.txt"),
    ("Folly", "texts/folly-LICENSE.txt"),
    ("glog", "texts/glog-COPYING.txt"),
    ("double-conversion", "texts/double-conversion-LICENSE.txt"),
    ("fmt", "texts/mit-fmt.txt"),
    ("Boost Software License 1.0", "texts/boost-BSL-1.0.txt"),
    ("LLVH / LLVM Support", "texts/llvh-LICENSE.txt"),
    ("LLVH ConvertUTF", "texts/llvh-unicode.txt"),
    ("LLVH regular expressions", "texts/llvh-regex.txt"),
    ("LLVH MD5 attribution", "texts/llvh-md5.txt"),
    ("Dragonbox", "texts/dragonbox-NOTICE.txt"),
    ("Dragonbox Apache option", "texts/dragonbox-LLVM.txt"),
    ("Lucent dtoa.c", "texts/dtoa-NOTICE.txt"),
    ("Lucent g_fmt.c", "texts/gfmt-NOTICE.txt"),
    ("ZIP / miniz Unlicense", "texts/zip-UNLICENSE.txt"),
    ("fast_float MIT option", "texts/fastfloat-LICENSE-MIT.txt"),
    ("fast_float Apache option", "texts/fastfloat-LICENSE-APACHE.txt"),
    ("fast_float Boost option", "texts/fastfloat-LICENSE-BOOST.txt"),
    ("SocketRocket 0.7.1 LICENSE", "texts/socketrocket-0.7.1-LICENSE.txt"),
    ("SocketRocket 0.7.1 PATENTS", "texts/socketrocket-0.7.1-PATENTS.txt"),
    ("SocketRocket 0.7.1 source header", "texts/socketrocket-0.7.1-HEADER.txt"),
    ("Apache License 2.0", "texts/apache-2.0.txt"),
)


def fail(message: str) -> None:
    raise SystemExit(message)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def require_version(version: str, build: str) -> None:
    if not VERSION_RE.fullmatch(version):
        fail(f"Marketing version must be dotted digits, found {version!r}")
    if not BUILD_RE.fullmatch(build):
        fail(f"Build number must be a positive integer, found {build!r}")


def apple_sdk() -> Path:
    value = os.environ.get("DROVER_APPLE_SDK")
    if not value:
        fail("Set DROVER_APPLE_SDK to the pinned React Native and Hermes Apple frameworks.")
    sdk = Path(value)
    if not sdk.is_dir():
        fail(f"Pinned Apple SDK is missing: {sdk}")
    return sdk


def verify_vendored_texts() -> dict[str, Path]:
    expected = {}
    for line in (NOTICES / "texts.sha256").read_text().splitlines():
        digest, name = line.split()
        expected[name] = digest
    loaded = {}
    for _, relative in VENDORED_TEXTS:
        path = NOTICES / relative
        name = path.name
        if not path.is_file():
            fail(f"Missing vendored notice text: {relative}")
        digest = sha256_file(path)
        if expected.get(name) != digest:
            fail(f"Vendored notice text changed: {name}")
        loaded[relative] = path
    if set(expected) != {Path(relative).name for _, relative in VENDORED_TEXTS}:
        fail("texts.sha256 does not match the Apple notice inventory.")
    return loaded


def pending_reviews() -> dict:
    pending = read_json(NOTICES / "pending-reviews.json")
    if pending.get("grantsApproval") is not False:
        fail("pending-reviews.json must not grant approval.")
    if pending.get("applicationId") != RELEASE_IDENTITY:
        fail("pending-reviews.json must name the production Apple identity.")
    if "items" not in pending:
        fail("pending-reviews.json must list remaining Apple license gates.")
    native_notices.require_inventory(native_notices.load_inventory(NOTICES / "components.json"), pending["items"])
    return pending


def open_reviews(platform: str) -> dict[str, list[str]]:
    """Map each review that still holds this platform to its missing evidence."""
    missing = {item["id"]: preview_approvals.status(platform, item, NOTICES)[0] for item in pending_reviews()["items"]}
    return {name: evidence for name, evidence in missing.items() if evidence}


def license_file(package_dir: Path) -> Path | None:
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING"):
        path = package_dir / name
        if path.is_file():
            return path
    return None


def load_js_packages(packages_path: Path) -> list[dict[str, str]]:
    recorded = read_json(packages_path).get("packages") or []
    if not recorded:
        fail("The Apple JavaScript package list is empty.")
    lock = read_json(CLIENT_ROOT / "package-lock.json")["packages"]
    allowed = native_notices.permitted_terms()
    loaded = []
    for key in recorded:
        meta = lock.get(key) or {}
        license_name = meta.get("license")
        if license_name not in allowed:
            fail(f"JavaScript package {key} is not on licenses/allowed.json.")
        package_dir = CLIENT_ROOT / key
        path = license_file(package_dir)
        license_text = None
        if path is not None:
            license_text = path.read_text().replace("\r\n", "\n")
        elif license_name == "MIT" and (
            "/@react-native/" in f"/{key}" or key.endswith("/metro-runtime") or "/metro-runtime" in key
        ):
            license_text = (NOTICES / "texts" / "mit-react-native.txt").read_text().replace("\r\n", "\n")
        if license_text is None:
            fail(f"JavaScript package {key} has no LICENSE file in {package_dir}.")
        loaded.append(
            {
                "key": key,
                "name": native_notices.npm_name(key, meta),
                "version": meta.get("version") or "",
                "license": license_name,
                "licenseText": license_text,
            }
        )
    loaded.sort(key=lambda item: item["key"])
    return loaded


def section(title: str, body: str) -> str:
    bar = "=" * 64
    return f"{bar}\n{title}\n{bar}\n\n{body.rstrip()}\n"


def verified_hermes_text(sdk: Path) -> str:
    hermes_license = sdk / "hermes" / "LICENSE"
    if not hermes_license.is_file():
        fail(f"Pinned Hermes license is missing: {hermes_license}")
    hermes_text = hermes_license.read_text().replace("\r\n", "\n")
    if sha256_bytes(hermes_text.encode()) != sha256_file(verify_vendored_texts()["texts/mit-hermes.txt"]):
        fail("Pinned Hermes LICENSE does not match the vendored MIT text.")
    return hermes_text


def review_section(platform: str) -> str:
    lines = []
    for item in pending_reviews()["items"]:
        missing, expires = preview_approvals.status(platform, item, NOTICES)
        if missing:
            lines.append(f"{native_notices.review_lines([item])} Status: open.")
        else:
            term = f" until {expires}" if expires else ""
            lines.append(f"- {item['id']} ({item['kind']}): {item['component']}. Status: approved{term}.")
    return section(
        "5. Maintainer reviews",
        f"Channel: {preview_approvals.PLATFORMS[platform]['channel']}\n"
        "Distribution stays closed while any review is open.\n\n" + "\n".join(lines),
    )


def notice_sections(platform: str, frameworks: list[str], js_packages: list[dict[str, str]], sdk: Path) -> str:
    """The notices that the iOS and Mac Catalyst packages share."""
    texts = verify_vendored_texts()
    vendored = [f"----- {title} -----\n{native_notices.notice_text(texts[key])}\n" for title, key in VENDORED_TEXTS]
    javascript = [
        f"----- {package['name']} {package['version']} ({package['license']}) -----\n{package['licenseText'].rstrip()}\n"
        for package in js_packages
    ]
    return "\n".join(
        [
            section("1. Native frameworks", "\n".join(frameworks)),
            section("2. Hermes 260318099.0.5", verified_hermes_text(sdk)),
            section(
                "3. Notices for components whose Apple frameworks omit LICENSE files",
                "The pinned React Native and Hermes xcframeworks ship no LICENSE files beside the binaries. "
                "The texts below are the tagged upstream notices already recorded for these versions. "
                "The MIT option applies to fast_float.\n\n" + "\n".join(vendored),
            ),
            section("4. JavaScript packages in the Apple host bundle", "\n".join(javascript)),
            review_section(platform),
            npm_notices.render(),
        ]
    )


def render_notices(*, version: str, build: str, js_packages: list[dict[str, str]], sdk: Path) -> str:
    parts = [
        "DroverHand Apple React host — third-party notices",
        f"Application: {RELEASE_IDENTITY}",
        f"Version: {version} ({build})",
        "These notices ship inside the app. Signing does not change them.",
        "This file grants no license approval and no permission to distribute.",
        "Maintainer reviews and their status are listed in section 5.",
        "",
        notice_sections(
            "ios",
            [
                "React Native 0.88.2 React.xcframework ios-arm64",
                "React Native 0.88.2 ReactNativeDependencies.xcframework ios-arm64",
                "Hermes 260318099.0.5 local/hermesvm.xcframework ios-arm64, built without Boost.Context",
                "Archive SHA-256 values are in client/apple/frameworks.sha256.",
            ],
            js_packages,
            sdk,
        ),
    ]
    return "\n".join(parts).rstrip() + "\n"


def verify_packaged_notices(path: Path, platform: str) -> None:
    """Require every notice in the exact app, word for word."""
    expected = {name: native_notices.notice_text(text) for name, text in verify_vendored_texts().items()}
    expected["the maintainer reviews"] = review_section(platform).rstrip()
    expected["the npm notices"] = npm_notices.render().rstrip()
    native_notices.require_packaged(path.read_text(encoding="utf-8"), expected, str(path))


def verify_framework_slices(frameworks: Path, target: str) -> None:
    """Tie the license evidence to the exact embedded binaries.

    Signing rewrites these files, so this check belongs to the unsigned candidate.
    """
    pins = read_json(APPLE_ROOT / "audit" / "pins.json")["shippedSlices"][target]
    embedded = sorted(path.name for path in frameworks.iterdir())
    if embedded != sorted(f"{name}.framework" for name in pins):
        fail(f"Embedded framework set changed: {', '.join(embedded)}. Review the notices of each one.")
    for name, digest in pins.items():
        binary = frameworks / f"{name}.framework" / name
        if not binary.is_file() or sha256_file(binary) != digest:
            fail(f"{name}.framework differs from the audited {target} slice. Repeat the Apple audit.")


def codesign_text(app: Path) -> str:
    result = subprocess.run(
        ["codesign", "-dv", "--verbose=2", str(app)],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"{result.stdout}{result.stderr}"


def load_plist(path: Path) -> dict:
    return plistlib.loads(path.read_bytes())
