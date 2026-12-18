#!/usr/bin/env python3
"""Check a built Apple development host without launching it."""
from pathlib import Path
import plistlib
import sys

FORBIDDEN = (
    "libcoreclr.dylib",
    "libxamarin-dotnet-coreclr.dylib",
    "Microsoft.iOS.dll",
    "embedded.mobileprovision",
)
IDENTITY = "ai.droverhand.client.dev"
RELEASE = "ai.droverhand.client"


def fail(message: str) -> None:
    raise SystemExit(message)


def payload_root(app: Path) -> Path:
    if (app / "Contents" / "Info.plist").exists():
        return app / "Contents"
    return app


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
    print(f"{app.name}: {identity}, unsigned development payload")


if __name__ == "__main__":
    main()
