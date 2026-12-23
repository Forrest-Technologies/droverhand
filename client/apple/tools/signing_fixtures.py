"""Offline harness for the TestFlight and Mac signing tests.

Runs the real scripts in a temporary copy of the packaging tree. Stand-ins for
every Apple signing, notary and disk image tool come first on PATH, so no real
keychain, certificate, signature, disk image or network is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "client/desktop"))

import package as desktop_package


TEAM = "TEAMSAMPLE"
PREFIX = "APPIDSAMPL"
CERTIFICATE = b"synthetic certificate"
FINGERPRINT = "A" * 40  # Synthetic codesign selector.
MACHO = bytes.fromhex("cffaedfe0c000001000000000600000000000000000000000000000000000000")
FRAMEWORKS = ("React", "ReactNativeDependencies", "hermesvm")
ARCHIVES = ("core.tar.gz", "dependencies.tar.gz", "hermes.tar.gz")

STAND_IN = r'''
import json, os, plistlib, shutil, sys, tarfile
from pathlib import Path
name, args = sys.argv[1], sys.argv[2:]
state = json.loads(Path(os.environ["FAKE_STATE"]).read_text())
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([name, *args]) + "\n")
def out(value):
    sys.stdout.buffer.write(value if isinstance(value, bytes) else value.encode())
def append(path, mark):
    with open(path, "ab") as file:
        file.write(mark)
if name == "security":
    if args[0] == "cms":
        out(Path(args[-1]).read_bytes())
    elif args[0] == "find-identity":
        out(state["identities"])
    elif args[0] == "find-certificate":
        out(state["certificates"])
elif name == "codesign":
    target = Path(args[-1])
    contents = target / "Contents" if (target / "Contents").is_dir() else target
    seal = contents / "_CodeSignature" / "CodeResources"
    if target.is_file():
        if "--force" in args:
            append(target, b"SIGNED")
        elif b"SIGNED" not in target.read_bytes():
            sys.exit(str(target) + ": code object is not signed at all")
        elif "--extract-certificates" in args:
            Path("codesign0").write_bytes(state["leaf"].encode())
        elif "-dv" in args:
            sys.stderr.write("Identifier=ai.droverhand.client.desktop\nTeamIdentifier=" + state["team"] + "\n")
    elif "--force" in args:
        entitlements = {}
        if "--entitlements" in args:
            entitlements = plistlib.loads(Path(args[args.index("--entitlements") + 1]).read_bytes())
        if target.suffix == ".app":
            entitlements.update(state["extraEntitlements"])
        seal.parent.mkdir(exist_ok=True)
        seal.write_text(json.dumps({"entitlements": entitlements}))
    elif not seal.is_file():
        sys.exit(str(target) + ": code object is not signed at all")
    elif "--verify" in args:
        pass
    elif "--extract-certificates" in args:
        Path("codesign0").write_bytes(state["leaf"].encode())
    elif "--entitlements" in args:
        signed = json.loads(seal.read_text())["entitlements"]
        if signed:
            out(plistlib.dumps(signed))
    else:
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        sys.stderr.write("Identifier=" + info["CFBundleIdentifier"] + "\nTeamIdentifier=" + state["team"] + "\n")
elif name == "hdiutil":
    # A plain tar stands in for the disk image. Tar ignores the signature marks after its end.
    if args[0] == "create":
        with tarfile.open(args[-1], "w") as image:
            image.add(args[args.index("-srcfolder") + 1], ".")
    elif args[0] == "attach":
        with tarfile.open(args[1]) as image:
            # Mount only the app. Never extract the absolute /Applications shortcut.
            mount = Path(args[args.index("-mountpoint") + 1])
            for entry in image:
                path = Path(entry.name)
                if not path.parts or path.parts[0] != "DroverHand.app" or entry.isdir():
                    continue
                if ".." in path.parts or not entry.isfile():
                    sys.exit("Unexpected mock disk image entry")
                destination = mount / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                with image.extractfile(entry) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
    elif args[0] == "detach":
        for item in Path(args[1]).iterdir():
            item.unlink() if item.is_symlink() or item.is_file() else shutil.rmtree(item)
elif name == "xcrun":
    if args[:2] == ["notarytool", "submit"]:
        out(json.dumps({"status": state["notary"], "id": "sample-submission"}))
    elif args[:2] == ["stapler", "staple"]:
        append(args[-1], b"STAPLED")
    elif "--show-sdk-version" in args:
        out("27.3\n")
    elif "--show-sdk-build-version" in args:
        out("24D50\n")
'''

# Fixed answers stay in the shell: starting Python for each one is slow.
SHELL_STAND_INS = {
    "lipo": 'printf "%s\\n" "$FAKE_ARCHES"',
    "vtool": 'case "$*" in */Resources/Desktop/*) FAKE_PLATFORM=MACOS;; esac; '
             'printf " platform %s\\n    minos 17.0\\n      sdk %s\\n" "$FAKE_PLATFORM" "$FAKE_BUILT_SDK"',
    "xcodebuild": 'printf "Xcode %s\\nBuild version 18D50\\n" "$FAKE_XCODE"',
    "sw_vers": "echo 26D50",
    "node": "echo v26.0.0",
}

# The same check that the notice reconciliation for #1836 adds. Used only until this tree has it.
SLICE_CHECK = '''

def verify_framework_slices(frameworks, target):
    pins = read_json(APPLE_ROOT / "audit" / "pins.json")["shippedSlices"][target]
    for name, digest in pins.items():
        if sha256_file(frameworks / f"{name}.framework" / name) != digest:
            fail(f"{name}.framework differs from the audited {target} slice. Repeat the Apple audit.")
'''

RENDER = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from apple_release import render_notices
from catalyst_release import render_catalyst_notices
packages = [{"name": "sample", "version": "1.0.0", "license": "MIT", "licenseText": "Sample"}]
sdk = Path(sys.argv[2])
Path(sys.argv[3]).write_text(render_notices(version="0.1.0", build="7", js_packages=packages, sdk=sdk))
Path(sys.argv[4]).write_text(render_catalyst_notices(version="0.1.0", js_packages=packages, sdk=sdk, app=Path(sys.argv[5])))
"""


DESKTOP_CODE = ("DroverHandDesktop", "python/lib/libpython3.13.dylib")
DESKTOP_OWN = (
    "drover/connector_cli/loop.py",
    "drover/desktop_screen/driver.json",
    *(f"drover/{file}" for file in desktop_package.FILES),
)


class SigningCase(unittest.TestCase):
    identity_kind = ""
    fake_platform = ""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.repo = self.root / "repo"
        self.apple = self.repo / "client" / "apple"
        self.tools = self.apple / "tools"
        ignore = shutil.ignore_patterns("__pycache__", "review")
        for relative in ("client/apple/tools", "client/apple/notices", "client/audit", "client/desktop", "licenses"):
            shutil.copytree(REPO / relative, self.repo / relative, ignore=ignore)
        for name in ("Info.production.plist", "PrivacyInfo.xcprivacy", "Release.entitlements"):
            shutil.copy(REPO / "client" / "apple" / name, self.apple / name)
        self.release_helpers = (self.tools / "apple_release.py").read_text()
        if "def verify_framework_slices(" not in self.release_helpers:
            (self.tools / "apple_release.py").write_text(self.release_helpers + SLICE_CHECK)
        self.pin_slices()
        # The real list names 92 files, and each one costs three stand-in processes.
        (self.repo / "client/desktop/code-macos-arm64.txt").write_text("\n".join(DESKTOP_CODE) + "\n")
        for name in DESKTOP_OWN:
            file = self.repo / "backend" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f"synthetic {name}")
        shutil.copy(REPO / "client/apple/README.md", self.apple)

        self.state = {
            "identities": self.listing(),
            "certificates": (
                f"SHA-256 hash: {hashlib.sha256(CERTIFICATE).hexdigest().upper()}\n"
                f"SHA-1 hash: {FINGERPRINT}\n-----BEGIN CERTIFICATE-----\n"
            ),
            "team": TEAM,
            "leaf": CERTIFICATE.decode(),
            "extraEntitlements": {},
            "notary": "Accepted",
        }
        self.log = self.root / "calls.log"
        self.log.touch()
        fakes = self.root / "bin"
        fakes.mkdir()
        (self.root / "stand_in.py").write_text(STAND_IN)
        python = f'exec "{sys.executable}" -IS "{self.root}/stand_in.py"'
        # These must never reach a real tool, even by mistake.
        logged = ("codesign", "security", "hdiutil", "xcrun", "spctl", "curl")
        for name, command in {**{item: f'{python} {item} "$@"' for item in logged}, **SHELL_STAND_INS}.items():
            path = fakes / name
            path.write_text(f"#!/bin/sh\n{command}\n")
            path.chmod(0o755)
        self.sdk = self.write_sdk()
        self.close_reviews()
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("DROVER_", "APPLE_", "MACOS_"))}
        self.env = {
            **kept,
            "PATH": f"{fakes}:{os.environ['PATH']}",
            "HOME": str(self.root / "home"),
            "FAKE_STATE": str(self.root / "state.json"),
            "FAKE_LOG": str(self.log),
            "FAKE_ARCHES": "arm64",
            "FAKE_PLATFORM": self.fake_platform,
            "FAKE_BUILT_SDK": "27.3",
            "FAKE_XCODE": "27.3",
            "DROVER_APPLE_SDK": str(self.sdk),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.keychain = self.root / "sample.keychain-db"
        self.keychain.touch()
        self.profile = self.root / "sample.profile"
        self.output = self.root / "out"
        self.notices = {"ios": self.root / "ios.txt", "mac": self.root / "mac.txt"}
        subprocess.run(
            [sys.executable, "-B", "-c", RENDER, self.tools, self.sdk, *self.notices.values(), self.write_desktop(self.root)],
            check=True,
        )
        # A stand-in that cannot start would let a lookup on PATH reach the real tool.
        self.assert_passes(self.run_tool(fakes / "security", "probe"))
        self.assertEqual(self.calls("security"), [["probe"]])
        self.log.write_text("")

    # Fixtures

    def pin_slices(self):
        digest = hashlib.sha256(MACHO).hexdigest()
        slices = {target: dict.fromkeys(FRAMEWORKS, digest) for target in ("ios-arm64", "ios-arm64_x86_64-maccatalyst")}
        (self.apple / "audit").mkdir()
        (self.apple / "audit" / "pins.json").write_text(json.dumps({"shippedSlices": slices}))

    def close_reviews(self):
        """Pin the synthetic frameworks, leaving the actual notice checks in place."""
        output = subprocess.check_output(
            [sys.executable, "-B", self.tools / "apple_preview.py", "scopes"], text=True
        )
        previews = {line.split()[0]: line.split()[2] for line in output.splitlines() if " scope " in line}
        (self.apple / "notices/preview-approvals.json").write_text(json.dumps({"previews": previews}))

    def reopen_reviews(self) -> str:
        """Restore the real policy, which must refuse the synthetic framework hashes."""
        shutil.rmtree(self.apple / "notices")
        shutil.copytree(REPO / "client" / "apple" / "notices", self.apple / "notices")
        return json.loads((self.apple / "notices" / "pending-reviews.json").read_text())["items"][0]["id"]

    def remove_slice_check(self):
        source = self.release_helpers.replace("def verify_framework_slices(", "def _removed(")
        (self.tools / "apple_release.py").write_text(source)

    def write_sdk(self) -> Path:
        sdk = self.root / "sdk"
        (sdk / "hermes").mkdir(parents=True)
        shutil.copy(self.apple / "notices" / "texts" / "mit-hermes.txt", sdk / "hermes" / "LICENSE")
        for name in ARCHIVES:
            (sdk / name).write_text(name)
        (self.apple / "frameworks.sha256").write_text(
            "".join(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n" for name in ARCHIVES)
        )
        return sdk

    def listing(self, kind=None, team=TEAM):
        return f'  1) {FINGERPRINT} "{kind or self.identity_kind}: Sample ({team})"\n     1 valid identities found\n'

    def write_profile_document(self, base: dict, granted: dict, *, entitlements=None, drop=(), **changes):
        granted = {**granted, **(entitlements or {})}
        profile = {
            "ApplicationIdentifierPrefix": [PREFIX],
            "TeamIdentifier": [TEAM],
            "ExpirationDate": datetime(2999, 1, 1),
            "DeveloperCertificates": [CERTIFICATE],
            **base,
            "Entitlements": granted,
            **changes,
        }
        for key in drop:
            granted.pop(key, None)
            profile.pop(key, None)
        self.profile.write_bytes(plistlib.dumps(profile))

    def write_framework(self, parent: Path, name: str):
        framework = parent / f"{name}.framework"
        framework.mkdir(parents=True)
        (framework / name).write_bytes(MACHO)
        (framework / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": f"sample.{name}", "CFBundleExecutable": name})
        )
        shutil.copy(self.apple / "PrivacyInfo.xcprivacy", framework)

    def write_desktop(self, app: Path) -> Path:
        """A desktop helper with stand-ins for its code and one Python package."""
        folder = app / "Contents/Resources/Desktop"
        info = folder / "packages/sample-1.0.0.dist-info"
        (info / "licenses").mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.4\nName: sample\nVersion: 1.0.0\nLicense-Expression: MIT\nLicense-File: LICENSE\n"
        )
        (info / "licenses/LICENSE").write_text("Sample")
        for name in DESKTOP_CODE:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(MACHO)
        for name in DESKTOP_OWN:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.repo / "backend" / name, folder / name)
        shutil.copy(self.repo / "client/desktop/helper.py", folder)
        compiled = folder / "drover/connector_cli/__pycache__"
        compiled.mkdir()
        (compiled / "loop.cpython-313.pyc").write_bytes(b"synthetic")
        return app

    def stub_packager(self, name: str, built: Path, arguments: str):
        """Stand in for the native build, which needs the pinned SDK."""
        ready = self.root / "ready"
        shutil.copytree(built, ready)
        shutil.rmtree(built)
        (self.tools / name).write_text(
            f'#!/bin/bash\nset -eu\n[[ "$*" == {arguments} ]]\necho \'["build"]\' >> "$FAKE_LOG"\n'
            f'mkdir -p "{built.parent}"\ncp -R "{ready}" "{built}"\n'
        )

    # Commands

    def run_tool(self, *command, **env):
        (self.root / "state.json").write_text(json.dumps(self.state))
        return subprocess.run(
            [str(item) for item in command], cwd=self.repo, env={**self.env, **env}, capture_output=True, text=True
        )

    def calls(self, name):
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [entry[1:] for entry in entries if entry[0] == name]

    def signatures(self):
        return [call for call in self.calls("codesign") if "--force" in call]

    def files(self, root: Path):
        return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def assert_passes(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_refused(self, result, message):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stdout + result.stderr)

    def assert_not_signed(self, message, **env):
        self.assert_refused(self.sign(**env), message)
        self.assertEqual(self.signatures(), [])
        self.assertFalse(self.output.exists())
