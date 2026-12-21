#!/usr/bin/env python3
"""Check a built Apple development host without launching it."""
from pathlib import Path
import plistlib
import subprocess
import sys

FORBIDDEN = (
    "libcoreclr.dylib",
    "libxamarin-dotnet-coreclr.dylib",
    "Microsoft.iOS.dll",
    "embedded.mobileprovision",
)
IDENTITY = "ai.droverhand.client.dev"
RELEASE = "ai.droverhand.client"
ACCESS_GROUP = "ai.droverhand.client.dev"


def fail(message: str) -> None:
    raise SystemExit(message)


def payload_root(app: Path) -> Path:
    if (app / "Contents" / "Info.plist").exists():
        return app / "Contents"
    return app


def codesign_text(app: Path) -> str:
    result = subprocess.run(
        ["codesign", "-dv", "--verbose=2", str(app)],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"{result.stdout}{result.stderr}"


def simulator_entitlements(app: Path) -> dict:
    result = subprocess.run(
        ["codesign", "-d", "--entitlements", ":-", str(app)],
        capture_output=True,
        check=False,
    )
    if result.stdout.strip() and plistlib.loads(result.stdout):
        fail("Simulator host signature must not claim restricted entitlements")
    executable = app / "DroverHandDev"
    dump = subprocess.check_output(
        ["otool", "-X", "-s", "__TEXT", "__entitlements", str(executable)], text=True
    )
    # otool displays an address followed by little-endian words on arm64.
    words = (word for line in dump.splitlines() for word in line.split()[1:])
    return plistlib.loads(b"".join(bytes.fromhex(word)[::-1] for word in words))


def verify_run_widget(root: Path, info: dict) -> None:
    widget = root / "PlugIns" / "RunWidget.appex"
    if "iPhoneSimulator" not in info.get("CFBundleSupportedPlatforms", []):
        if widget.exists() or "NSSupportsLiveActivities" in info:
            fail("Only the simulator can package RunWidget")
        return
    if info.get("NSSupportsLiveActivities") is not True or not (widget / "RunWidget").is_file():
        fail("Simulator host must include RunWidget and enable Live Activities")
    extension = plistlib.loads((widget / "Info.plist").read_bytes())
    if extension.get("CFBundleIdentifier") != IDENTITY + ".RunWidget":
        fail("RunWidget must use the development host identifier")
    point = extension.get("NSExtension", {}).get("NSExtensionPointIdentifier")
    if point != "com.apple.widgetkit-extension":
        fail("RunWidget must be a WidgetKit extension")
    for key in ("CFBundleVersion", "CFBundleShortVersionString", "CFBundleSupportedPlatforms"):
        if extension.get(key) != info[key]:
            fail(f"RunWidget must match the host's {key}")


def verify_simulator_signature(app: Path) -> None:
    detail = codesign_text(app)
    if "Signature=adhoc" not in detail:
        fail("Simulator development host must be ad-hoc signed for Keychain access")
    if "TeamIdentifier=not set" not in detail:
        fail("Simulator development host must not carry a team identifier")
    entitlements = simulator_entitlements(app)
    groups = entitlements.get("keychain-access-groups")
    if groups != [ACCESS_GROUP]:
        fail(f"Simulator Keychain access group must be {ACCESS_GROUP}, found {groups}")
    identifier = entitlements.get("application-identifier")
    if identifier != ACCESS_GROUP:
        fail(f"Simulator application identifier must be {ACCESS_GROUP}, found {identifier}")
    unexpected = set(entitlements) - {"application-identifier", "keychain-access-groups"}
    if unexpected:
        fail(f"Simulator payload has unexpected entitlements: {sorted(unexpected)}")


def verify_unsigned_device(app: Path) -> None:
    detail = codesign_text(app)
    if "code object is not signed at all" not in detail:
        fail("Device development hosts must stay unsigned")


def verify_catalyst_payload(app: Path) -> None:
    detail = codesign_text(app)
    if "TeamIdentifier=not set" not in detail and "code object is not signed at all" not in detail:
        fail("Catalyst development hosts must not carry a team identifier")
    result = subprocess.run(
        ["codesign", "-d", "--entitlements", ":-", str(app)],
        capture_output=True,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        entitlements = plistlib.loads(result.stdout)
        if entitlements:
            fail("Catalyst development hosts must not carry simulator Keychain entitlements")


def main() -> None:
    if len(sys.argv) != 2:
        fail("Usage: verify-payload.py <app>")
    app = Path(sys.argv[1])
    if not app.is_dir():
        fail(f"Missing app bundle: {app}")
    root = payload_root(app)
    info_path = root / "Info.plist" if root != app else app / "Info.plist"
    if root != app:
        info_path = root / "Info.plist"
        executable = root / "MacOS" / "DroverHandDev"
        frameworks = root / "Frameworks"
        bundle = root / "Resources" / "main.jsbundle"
        if not bundle.exists():
            bundle = root / "main.jsbundle"
    else:
        executable = app / "DroverHandDev"
        frameworks = app / "Frameworks"
        bundle = app / "main.jsbundle"
    info = plistlib.loads(info_path.read_bytes())
    identity = info.get("CFBundleIdentifier")
    if identity != IDENTITY:
        fail(f"Expected bundle identifier {IDENTITY}, found {identity}")
    if identity == RELEASE:
        fail("Development host must not use the release identifier")
    if not executable.is_file():
        fail(f"Missing executable: {executable}")
    if not bundle.is_file():
        fail(f"Missing Hermes bundle: {bundle}")
    for name in ("React.framework", "ReactNativeDependencies.framework", "hermesvm.framework"):
        if not (frameworks / name).exists():
            fail(f"Missing embedded framework: {name}")
    names = {path.name for path in app.rglob("*") if path.is_file()}
    for banned in FORBIDDEN:
        if banned in names:
            fail(f"Managed or signing payload is present: {banned}")
    if any(name.endswith(".dll") for name in names):
        fail("A .NET assembly is present in the Apple host")
    verify_run_widget(root, info)
    platforms = info.get("CFBundleSupportedPlatforms") or []
    if "iPhoneSimulator" in platforms:
        verify_simulator_signature(app)
        print(f"{app.name}: {identity}, ad-hoc signed simulator payload")
        return
    if "iPhoneOS" in platforms:
        verify_unsigned_device(app)
        print(f"{app.name}: {identity}, unsigned development payload")
        return
    verify_catalyst_payload(app)
    print(f"{app.name}: {identity}, unsigned development payload")


if __name__ == "__main__":
    main()
