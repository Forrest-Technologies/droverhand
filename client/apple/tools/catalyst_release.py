"""Shared helpers for the unsigned Mac Catalyst release candidate."""
from __future__ import annotations

import filecmp
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apple_push_config import apply_info_plist, catalyst_push_config
from apple_release import (
    DISPLAY_NAME,
    EXECUTABLE,
    NOTICE_ASSET,
    RELEASE_IDENTITY,
    fail,
    load_js_packages,
    notice_sections,
    section,
)
import build as desktop_build
import desktop_notices
import package as desktop_package


APPLE_ROOT = Path(__file__).resolve().parents[1]
CLIENT_ROOT = APPLE_ROOT.parent
REPO_ROOT = CLIENT_ROOT.parent
FIXTURES = Path(__file__).resolve().parent / "catalyst-fixtures"
MAC_IDENTITY = RELEASE_IDENTITY
DEV_IDENTITY = "ai.droverhand.client.dev"
MINIMUM_SYSTEM_VERSION = "14.0"
MINIMUM_OS_VERSION = "17.0"
CATALYST_SLICE = "ios-arm64_x86_64-maccatalyst"
ENTITLEMENTS_NAME = "Catalyst.entitlements"
ICON_NAME = "DroverHand.icns"
DESKTOP = Path("Contents/Resources/Desktop")
DESKTOP_PROGRAM = "DroverHandDesktop"
DESKTOP_IDENTITY = f"{RELEASE_IDENTITY}.desktop"
# Thin and universal files, in both byte orders.
VERSION_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(-preview\.([0-9]+))?$")
FORBIDDEN_ENTITLEMENTS = (
    "com.apple.security.cs.allow-jit",
    "com.apple.security.cs.allow-unsigned-executable-memory",
    "com.apple.security.cs.disable-library-validation",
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
IOS_HERMES_SLICE = "hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework/ios-arm64/hermesvm.framework"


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


MAC_APS = "com.apple.developer.aps-environment"


def planned_entitlements() -> dict:
    push = catalyst_push_config()
    return {
        **({MAC_APS: push.aps_environment} if push.configured else {}),
        "com.apple.security.device.audio-input": True,
        "keychain-access-groups": [f"$(AppIdentifierPrefix){MAC_IDENTITY}"],
    }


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
    source = apply_info_plist(load_plist(APPLE_ROOT / "Info.production.plist"), catalyst_push_config())
    source["CFBundleIdentifier"] = MAC_IDENTITY
    source["CFBundleDisplayName"] = DISPLAY_NAME
    source["CFBundleName"] = DISPLAY_NAME
    source["CFBundleExecutable"] = EXECUTABLE
    source["CFBundleShortVersionString"] = parsed["shortVersion"]
    source["CFBundleVersion"] = parsed["bundleVersion"]
    source.pop("UIRequiredDeviceCapabilities", None)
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
    if status not in {"unsigned", "signed", "signed-notarized"}:
        fail(f"Unsupported DMG status {status}")
    if architecture not in {"arm64", "x64"}:
        fail(f"Unsupported Mac architecture {architecture}")
    return f"drover-macos-{architecture}-{version}-{status}.dmg"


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
        fail("Catalyst packaging must not copy the iOS Hermes slice")
    return found


def _same_contents(left: Path, right: Path) -> bool:
    if left.is_symlink() or right.is_symlink():
        return False
    if left.is_file() and right.is_file():
        return filecmp.cmp(left, right, shallow=False)
    if not left.is_dir() or not right.is_dir():
        return False
    names = {item.name for item in left.iterdir()}
    return names == {item.name for item in right.iterdir()} and all(
        _same_contents(left / name, right / name) for name in names
    )


def restore_framework_links(framework: Path) -> None:
    """The pinned React archives expand the Catalyst framework links into copies."""
    versions = framework / "Versions"
    version = versions / "A"
    if versions.is_symlink() or version.is_symlink() or not version.is_dir():
        fail(f"Unexpected framework version in {framework.name}")
    for path, target in (
        (versions / "Current", "A"),
        (framework / framework.stem, f"Versions/Current/{framework.stem}"),
        (framework / "Resources", "Versions/Current/Resources"),
    ):
        if path.is_symlink() and os.readlink(path) == target:
            continue
        if not _same_contents(path, path.parent / target):
            fail(f"Unexpected framework copy at {path}")
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        path.symlink_to(target)

    # macOS signs the version directory. Keep the shipped bundles and privacy manifest inside it.
    for item in list(framework.iterdir()):
        if item.name in {"Headers", "Modules"}:
            target = f"Versions/Current/{item.name}"
            if item.is_symlink() and os.readlink(item) == target:
                continue
            if item.is_symlink() or not item.is_dir() or (version / item.name).exists():
                fail(f"Unexpected framework directory at {item}")
            item.rename(version / item.name)
            item.symlink_to(target)
        elif item.suffix in {".bundle", ".xcprivacy"}:
            destination = version / "Resources" / item.name
            if item.is_symlink() or destination.exists() or destination.is_symlink():
                fail(f"Unexpected framework resource at {item}")
            item.rename(destination)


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
    """Every Mach-O file, the most deeply nested first."""
    found = [path for path in root.rglob("*") if desktop_build.is_code(path)]
    return sorted(found, key=lambda item: len(item.parts), reverse=True)


def desktop_code(app: Path) -> list[Path]:
    """The code of the desktop helper in signing order: its libraries, then its program."""
    folder = app / DESKTOP
    program = folder / DESKTOP_PROGRAM
    code = nested_macho_files(folder)
    # The reviewed list, and not the app, says what gets this app's signature.
    changed = {str(path.relative_to(folder)) for path in code} ^ set(desktop_build.code("macos-arm64"))
    if changed:
        fail(f"Missing or unexpected code in the desktop helper: {', '.join(sorted(changed))}")
    if any(path.is_symlink() for path in folder.rglob("*")):
        fail("The desktop helper must hold no links.")
    # This finds an app from another commit. Python runs the compiled copies beside these files, and
    # like main.jsbundle those come from the build that runs just before the signing.
    own = {**desktop_package.own_files(), DESKTOP_PROGRAM: program}
    held = {
        str(path.relative_to(folder)): path
        for path in folder.rglob("*")
        if path.is_file() and path.suffix != ".pyc" and path.relative_to(folder).parts[0] not in ("packages", "python")
    }
    different = [name for name in own.keys() & held.keys() if not filecmp.cmp(own[name], held[name], shallow=False)]
    if own.keys() != held.keys() or different:
        names = sorted({*(own.keys() ^ held.keys()), *different})
        fail(f"The desktop helper was built from another version: {', '.join(names)}")
    libraries = [path for path in code if path != program]
    for path in code:
        if "arm64" not in macho_arches(path) or macho_platform(path) != "MACOS":
            fail(f"{path.relative_to(folder)} must be built for macOS on arm64.")
    return [*libraries, program]


def desktop_section(app: Path) -> str:
    return section("Desktop control", desktop_notices.render(app / DESKTOP))


def render_catalyst_notices(*, version: str, js_packages: list[dict[str, str]], sdk: Path, app: Path) -> str:
    parsed = parse_macos_version(version)
    parts = [
        "DroverHand Mac Catalyst host — third-party notices",
        f"Application: {MAC_IDENTITY}",
        f"Version: {parsed['shortVersion']} ({parsed['bundleVersion']})",
        "These notices ship inside the app. Signing does not change them.",
        "This file grants no license approval and no permission to distribute.",
        "Maintainer reviews and their status are listed in section 5.",
        "",
        notice_sections(
            "mac",
            [
                f"React Native 0.88.2 React.xcframework {CATALYST_SLICE}",
                f"React Native 0.88.2 ReactNativeDependencies.xcframework {CATALYST_SLICE}",
                f"Hermes 260318099.0.5 stock hermesvm.xcframework {CATALYST_SLICE}",
                "Archive SHA-256 values are in client/apple/frameworks.sha256.",
                "Catalyst uses the Mac slice of the upstream archive.",
            ],
            js_packages,
            sdk,
        ),
        desktop_section(app),
    ]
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
        app=app,
    )
    if f"Application: {MAC_IDENTITY}" not in notices.splitlines() or "5. Maintainer reviews" not in notices:
        fail("Catalyst notices must name the current Mac identity and the maintainer reviews")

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
