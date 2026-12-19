"""Shared helpers for the unsigned Mac Catalyst release candidate."""
from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_release import (
    DISPLAY_NAME,
    EXECUTABLE,
    NOTICE_ASSET,
    fail,
    load_js_packages,
    pending_reviews,
    npm_notices,
    sha256_bytes,
    sha256_file,
    verify_vendored_texts,
)


APPLE_ROOT = Path(__file__).resolve().parents[1]
CLIENT_ROOT = APPLE_ROOT.parent
REPO_ROOT = CLIENT_ROOT.parent
FIXTURES = Path(__file__).resolve().parent / "catalyst-fixtures"
MAC_IDENTITY = "com.forresttechnologies.drover.client"
DEV_IDENTITY = "ai.droverhand.client.dev"
IOS_RELEASE_IDENTITY = "ai.droverhand.client"
MINIMUM_SYSTEM_VERSION = "14.0"
MINIMUM_OS_VERSION = "17.0"
CATALYST_SLICE = "ios-arm64_x86_64-maccatalyst"
HANDOFF_NAME = "catalyst-handoff.json"
ARCHIVE_NAME = "catalyst-app.tar.gz"
ENTITLEMENTS_NAME = "Catalyst.entitlements"
APP_NAME = "DroverHand.app"
ICON_NAME = "DroverHand.icns"
VERSION_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(-preview\.([0-9]+))?$")
FORBIDDEN_ENTITLEMENTS = (
    "com.apple.security.cs.allow-jit",
    "com.apple.security.cs.allow-unsigned-executable-memory",
    "com.apple.security.cs.disable-library-validation",
)
SIGNING_ORDER = (
    "nested-framework-macho",
    "framework-bundles",
    "main-executable",
    "app-bundle",
    "disk-image",
)
MAC_SECRETS = (
    "MACOS_CERTIFICATE_BASE64",
    "MACOS_CERTIFICATE_PASSWORD",
    "APPLE_NOTARY_KEY_BASE64",
    "APPLE_NOTARY_KEY_ID",
    "APPLE_NOTARY_ISSUER_ID",
)
REQUIRED_USAGE = {
    "NSMicrophoneUsageDescription": "Use the microphone to talk to a bot on a call.",
    "NSLocalNetworkUsageDescription": "Connect to the DroverHand server you choose on your network.",
}
SDK_SLICES = {
    "React.framework": f"core/React.xcframework/{CATALYST_SLICE}/React.framework",
    "ReactNativeDependencies.framework": (
        "dependencies/packages/react-native/third-party/"
        f"ReactNativeDependencies.xcframework/{CATALYST_SLICE}/ReactNativeDependencies.framework"
    ),
    "hermesvm.framework": (
        "hermes/destroot/Library/Frameworks/universal/"
        f"hermesvm.xcframework/{CATALYST_SLICE}/hermesvm.framework"
    ),
}
IOS_HERMES_SLICE = "local/hermesvm.xcframework"


def parse_macos_version(version: str) -> dict[str, str]:
    match = VERSION_RE.fullmatch(version)
    if match is None:
        fail("version must have the form 1.2.3 or 1.2.3-preview.1")
    major, minor, patch, _, preview = match.groups()
    revision = int(preview) if preview is not None else 99999
    if preview is not None and revision > 99998:
        fail("preview number must be at most 99998")
    return {
        "version": version,
        "shortVersion": f"{major}.{minor}.{patch}",
        "bundleVersion": f"{major}.{minor}.{int(patch) * 100000 + revision}",
    }


def planned_entitlements() -> dict:
    return {
        "com.apple.security.device.audio-input": True,
        "keychain-access-groups": [f"$(AppIdentifierPrefix){MAC_IDENTITY}"],
    }


def signing_entitlements(prefix: str) -> dict:
    if not re.fullmatch(r"[A-Z0-9]{10}", prefix):
        raise ValueError("Provide the verified ten-character Mac App ID prefix without a trailing dot")
    resolved = planned_entitlements()
    resolved["keychain-access-groups"] = [f"{prefix}.{MAC_IDENTITY}"]
    return resolved


def write_entitlements(path: Path) -> None:
    payload = planned_entitlements()
    unexpected = [key for key in FORBIDDEN_ENTITLEMENTS if key in payload]
    if unexpected:
        fail(f"Catalyst entitlements must not carry {unexpected}")
    path.write_bytes(plistlib.dumps(payload, fmt=plistlib.FMT_XML))


def load_plist(path: Path) -> dict:
    return plistlib.loads(path.read_bytes())


def write_info_plist(path: Path, version: str) -> dict[str, str]:
    parsed = parse_macos_version(version)
    source = load_plist(APPLE_ROOT / "Info.production.plist")
    source["CFBundleIdentifier"] = MAC_IDENTITY
    source["CFBundleDisplayName"] = DISPLAY_NAME
    source["CFBundleName"] = DISPLAY_NAME
    source["CFBundleExecutable"] = EXECUTABLE
    source["CFBundleShortVersionString"] = parsed["shortVersion"]
    source["CFBundleVersion"] = parsed["bundleVersion"]
    source["CFBundleSupportedPlatforms"] = ["MacOSX"]
    source["LSRequiresIPhoneOS"] = False
    source["LSMinimumSystemVersion"] = MINIMUM_SYSTEM_VERSION
    source["MinimumOSVersion"] = MINIMUM_OS_VERSION
    source["CFBundleIconFile"] = "DroverHand"
    source["NSHighResolutionCapable"] = True
    if source["CFBundleIdentifier"] != MAC_IDENTITY:
        fail("Catalyst candidate must keep the current Mac identity")
    path.write_bytes(plistlib.dumps(source, fmt=plistlib.FMT_XML))
    return parsed


def dmg_name(version: str, status: str = "unsigned", architecture: str = "arm64") -> str:
    parse_macos_version(version)
    if status not in {"unsigned", "signed-notarized"}:
        fail(f"Unsupported DMG status {status}")
    if architecture not in {"arm64", "x64"}:
        fail(f"Unsupported Mac architecture {architecture}")
    return f"drover-macos-{architecture}-{version}-{status}.dmg"


def handoff_document(version: str, architecture: str = "arm64") -> dict:
    parsed = parse_macos_version(version)
    return {
        "optIn": True,
        "defaultPipeline": "dotnet-desktop-dmg",
        "identity": MAC_IDENTITY,
        "executable": EXECUTABLE,
        "app": APP_NAME,
        "archive": ARCHIVE_NAME,
        "entitlements": ENTITLEMENTS_NAME,
        "handoff": HANDOFF_NAME,
        "dmg": dmg_name(version, "unsigned", architecture),
        "status": "unsigned",
        "version": parsed["version"],
        "shortVersion": parsed["shortVersion"],
        "bundleVersion": parsed["bundleVersion"],
        "hardenedRuntime": True,
        "allowJit": False,
        "signingOrder": list(SIGNING_ORDER),
        "catalystSlice": CATALYST_SLICE,
        "hermesSource": SDK_SLICES["hermesvm.framework"],
        "replacesWhenOptedIn": {
            "macosBuildPublish": "dotnet publish src/Drover.Native ... -r osx-arm64",
            "macosBuildPackage": 'scripts/package-desktop-macos.sh artifacts/publish artifacts/package "$VERSION"',
            "macosFinalizeUnpack": "tar -xzf unsigned/publish.tar.gz -C publish",
            "macosFinalizePackage": 'scripts/package-desktop-macos.sh publish release "$VERSION" [signed-notarized "$identity"]',
        },
        "preserves": {
            "identity": MAC_IDENTITY,
            "dmgName": "drover-macos-$architecture-$version-$status.dmg",
            "secrets": list(MAC_SECRETS),
            "notarize": "xcrun notarytool submit",
            "staple": "xcrun stapler staple",
        },
        "laterSigner": "client/apple/tools/sign-catalyst.sh",
        "forbidden": [
            "scripts/package-desktop-macos.sh",
            "com.apple.security.cs.allow-jit",
            "scripts/check-macos-app.sh",
        ],
    }


def write_handoff(path: Path, version: str, architecture: str = "arm64") -> dict:
    document = handoff_document(version, architecture)
    path.write_text(json.dumps(document, indent=2) + "\n")
    return document


def apple_sdk() -> Path:
    value = os.environ.get("DROVER_APPLE_SDK")
    if value:
        sdk = Path(value)
        if not sdk.is_dir():
            fail(f"Pinned Apple SDK is missing: {sdk}")
        return sdk
    local = APPLE_ROOT / ".sdk"
    if (local / "core").is_dir():
        return local
    fail("Set DROVER_APPLE_SDK to the pinned React Native and Hermes Apple frameworks.")
    raise AssertionError("unreachable")


def require_catalyst_slices(sdk: Path) -> dict[str, Path]:
    found = {}
    for name, relative in SDK_SLICES.items():
        path = sdk / relative
        if not path.is_dir():
            fail(f"Missing Catalyst framework slice: {path}")
        found[name] = path
    ios_hermes = sdk / IOS_HERMES_SLICE
    catalyst_hermes = found["hermesvm.framework"]
    if catalyst_hermes.resolve() == ios_hermes.resolve():
        fail("Catalyst packaging must not copy the iOS Hermes rebuild")
    return found


def framework_binary(framework: Path) -> Path:
    name = framework.name.removesuffix(".framework")
    candidates = [
        framework / name,
        framework / "Versions" / "Current" / name,
        framework / "Versions" / "A" / name,
    ]
    for path in candidates:
        if path.is_file():
            return path
    fail(f"Missing framework binary in {framework}")
    raise AssertionError("unreachable")


def macho_arches(binary: Path) -> list[str]:
    result = subprocess.run(
        ["lipo", "-archs", str(binary)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        fail(f"Could not read architectures for {binary}: {result.stderr.strip()}")
    return result.stdout.split()


def macho_platform(binary: Path) -> str:
    result = subprocess.run(
        ["vtool", "-show-build", str(binary)],
        capture_output=True,
        text=True,
        check=False,
    )
    text = f"{result.stdout}{result.stderr}"
    if result.returncode != 0:
        fail(f"Could not read Mach-O platform for {binary}: {text.strip()}")
    return parse_vtool_platform(text)


def parse_vtool_platform(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("platform "):
            return stripped.split(None, 1)[1]
    fail("Mach-O build version is missing a platform")
    raise AssertionError("unreachable")


def require_catalyst_macho(binary: Path) -> None:
    arches = macho_arches(binary)
    if "arm64" not in arches:
        fail(f"{binary} is missing the arm64 slice, found {arches}")
    platform = macho_platform(binary)
    if platform != "MACCATALYST":
        fail(f"{binary} must be Mac Catalyst, found platform {platform}")


def codesign_text(app: Path) -> str:
    result = subprocess.run(
        ["codesign", "-dv", "--verbose=2", str(app)],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"{result.stdout}{result.stderr}"


def nested_macho_files(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        result = subprocess.run(
            ["file", "-b", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if "Mach-O" in result.stdout:
            found.append(path)
    found.sort(key=lambda item: len(item.parts), reverse=True)
    return found


def render_catalyst_notices(*, version: str, js_packages: list[dict[str, str]], sdk: Path) -> str:
    parsed = parse_macos_version(version)
    texts = verify_vendored_texts()
    pending = pending_reviews()
    hermes_license = sdk / "hermes" / "LICENSE"
    if not hermes_license.is_file():
        fail(f"Pinned Hermes license is missing: {hermes_license}")
    hermes_text = hermes_license.read_text().replace("\r\n", "\n")
    if sha256_bytes(hermes_text.encode()) != sha256_file(texts["texts/mit-hermes.txt"]):
        fail("Pinned Hermes LICENSE does not match the vendored MIT text.")

    def section(title: str, body: str) -> str:
        bar = "=" * 64
        return f"{bar}\n{title}\n{bar}\n\n{body.rstrip()}\n"

    parts = [
        "DroverHand Mac Catalyst host — third-party notices",
        f"Application: {MAC_IDENTITY}",
        f"Version: {parsed['shortVersion']} ({parsed['bundleVersion']})",
        "These notices ship with the unsigned Catalyst candidate.",
        "This file grants no license approval and no permission to distribute.",
        "Pending maintainer reviews remain listed at the end.",
        "",
        section(
            "1. Native frameworks",
            "\n".join(
                [
                    f"React Native 0.88.2 React.xcframework {CATALYST_SLICE}",
                    f"React Native 0.88.2 ReactNativeDependencies.xcframework {CATALYST_SLICE}",
                    f"Hermes 260318099.0.5 stock hermesvm.xcframework {CATALYST_SLICE}",
                    "Archive SHA-256 values are in client/apple/frameworks.sha256.",
                    "The iOS local/hermesvm.xcframework rebuild is not the Catalyst copy source.",
                ]
            ),
        ),
        section("2. Hermes 260318099.0.5", hermes_text),
    ]
    vendored_order = [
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
        ("Apache License 2.0", "texts/apache-2.0.txt"),
    ]
    vendored_blocks = []
    for title, key in vendored_order:
        vendored_blocks.append(
            f"----- {title} -----\n{texts[key].read_text().replace(chr(13)+chr(10), chr(10)).rstrip()}\n"
        )
    parts.append(
        section(
            "3. Notices for components whose Apple frameworks omit LICENSE files",
            "The pinned React Native and Hermes xcframeworks ship no LICENSE files beside the binaries. "
            "The texts below are the tagged upstream notices already recorded for these versions.\n\n"
            + "\n".join(vendored_blocks),
        )
    )
    js_blocks = []
    for package in js_packages:
        js_blocks.append(
            f"----- {package['name']} {package['version']} ({package['license']}) -----\n"
            f"{package['licenseText'].rstrip()}\n"
        )
    parts.append(section("4. JavaScript packages in the Apple host bundle", "\n".join(js_blocks)))
    pending_lines = [f"- {item['id']}: {item['reason']}" for item in pending["items"]]
    parts.append(
        section(
            "5. Pending maintainer reviews",
            "Distribution stays closed while any of these remain.\n\n" + "\n".join(pending_lines),
        )
    )
    parts.append(npm_notices.render())
    return "\n".join(parts).rstrip() + "\n"


def package_notices(*, version: str, js_packages: Path, app: Path, sdk: Path) -> Path:
    parse_macos_version(version)
    resources = app / "Contents" / "Resources"
    if not resources.is_dir():
        fail(f"Catalyst notices need a Mac bundle Resources directory: {resources}")
    notices = render_catalyst_notices(
        version=version,
        js_packages=load_js_packages(js_packages),
        sdk=sdk,
    )
    if MAC_IDENTITY not in notices or "Pending maintainer reviews" not in notices:
        fail("Catalyst notices must name the current Mac identity and remaining reviews")
    if IOS_RELEASE_IDENTITY in notices.split("Application:", 1)[-1][:80]:
        fail("Catalyst notices must not use the iOS production identity")
    path = resources / NOTICE_ASSET
    path.write_text(notices)
    return path


def inspect_layout(app: Path) -> dict[str, Path]:
    if not app.is_dir():
        fail(f"Missing app bundle: {app}")
    if (app / "Info.plist").exists() and not (app / "Contents" / "Info.plist").exists():
        fail("Catalyst candidate must use a Mac Contents bundle, not an iOS layout")
    contents = app / "Contents"
    paths = {
        "info": contents / "Info.plist",
        "executable": contents / "MacOS" / EXECUTABLE,
        "frameworks": contents / "Frameworks",
        "bundle": contents / "Resources" / "main.jsbundle",
        "privacy": contents / "Resources" / "PrivacyInfo.xcprivacy",
        "notices": contents / "Resources" / NOTICE_ASSET,
        "icon": contents / "Resources" / ICON_NAME,
        "pkginfo": contents / "PkgInfo",
    }
    return paths
