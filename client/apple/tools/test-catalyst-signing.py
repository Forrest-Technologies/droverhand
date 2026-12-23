#!/usr/bin/env python3
"""Exercise Mac signing and notarization with synthetic inputs and stand-ins. See signing_fixtures.py."""
from __future__ import annotations

import hashlib
import json
import plistlib
import shutil
import sys
import tarfile
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catalyst_release import CATALYST_SLICE, MAC_IDENTITY, write_entitlements, write_info_plist
from signing_fixtures import FINGERPRINT, FRAMEWORKS, MACHO, PREFIX, TEAM, SigningCase


APP_ID = f"{PREFIX}.{MAC_IDENTITY}"
NOTARY = "sample-notary-profile"


class CatalystSigningTest(SigningCase):
    identity_kind = "Developer ID Application"
    fake_platform = "MACCATALYST"

    def setUp(self):
        super().setUp()
        self.candidate = self.apple / "build" / "catalyst-release"
        self.app = self.candidate / "DroverHand.app"
        self.signed = self.output / "drover-macos-arm64-0.1.0-signed.dmg"
        self.notarized = self.output / "drover-macos-arm64-0.1.0-signed-notarized.dmg"
        self.write_profile()
        self.write_candidate()

    # Fixtures

    def write_profile(self, **changes):
        self.write_profile_document(
            {"Platform": ["OSX"], "ProvisionsAllDevices": True},
            {
                "com.apple.application-identifier": APP_ID,
                "com.apple.developer.team-identifier": TEAM,
                "keychain-access-groups": [f"{PREFIX}.*"],
            },
            **changes,
        )

    def write_candidate(self):
        shutil.rmtree(self.candidate, ignore_errors=True)
        contents = self.app / "Contents"
        resources = contents / "Resources"
        resources.mkdir(parents=True)
        (contents / "MacOS").mkdir()
        (contents / "MacOS" / "DroverHand").write_bytes(MACHO)
        (contents / "PkgInfo").write_text("APPL????")
        write_info_plist(contents / "Info.plist", "0.1.0")
        (resources / "main.jsbundle").write_text("synthetic bundle")
        (resources / "DroverHand.icns").write_text("synthetic icon")
        shutil.copy(self.apple / "PrivacyInfo.xcprivacy", resources)
        shutil.copy(self.notices["mac"], resources / "THIRD-PARTY-NOTICES.txt")
        for name in FRAMEWORKS:
            self.write_framework(contents / "Frameworks", name)
        self.write_desktop(self.app)
        write_entitlements(self.candidate / "Catalyst.entitlements")

    def sign(self, **env):
        return self.run_tool(
            self.tools / "sign-catalyst.sh",
            "0.1.0", self.candidate, self.profile, FINGERPRINT, self.keychain, self.output, **env,
        )

    def notarize(self):
        return self.run_tool(self.tools / "notarize-catalyst.sh", "0.1.0", self.signed, NOTARY, self.output)

    def uploads(self):
        return [call for call in self.calls("xcrun") if call[:2] == ["notarytool", "submit"]]

    # Signing

    def test_mac_push_checks_project_profile_and_signed_entitlement(self):
        project = str(uuid.uuid4())
        push = {"DROVER_APPLE_EXPO_PROJECT_ID": project, "DROVER_APPLE_APS_ENVIRONMENT": "production"}
        key = "com.apple.developer.aps-environment"
        with patch.dict("os.environ", push):
            self.write_candidate()
        info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertEqual(info["DroverExpoProjectId"], project)
        self.assert_not_signed("Expo project does not match")
        self.write_profile(entitlements={"aps-environment": "production"})
        self.assert_not_signed("production Mac push", **push)
        self.write_profile(entitlements={key: "development"})
        self.assert_not_signed("production Mac push", **push)
        self.write_profile(entitlements={key: "production"})
        self.assert_passes(self.sign(**push))
        with tarfile.open(self.signed) as image:
            with image.extractfile("./DroverHand.app/Contents/_CodeSignature/CodeResources") as seal:
                entitlements = json.load(seal)["entitlements"]
        self.assertEqual(entitlements[key], "production")
        self.assertNotIn("aps-environment", entitlements)

    def test_signs_inside_out_with_the_hardened_runtime(self):
        self.assert_passes(self.sign())
        signed = self.signatures()
        self.assertEqual(
            [Path(call[-1]).name for call in signed],
            [
                "libpython3.13.dylib", "DroverHandDesktop",
                *(f"{name}.framework" for name in FRAMEWORKS), "DroverHand.app", self.signed.name,
            ],
        )
        for call in signed:
            self.assertIn("--timestamp", call)
            self.assertNotIn("--deep", call)
            self.assertEqual(call[call.index("--sign") + 1], FINGERPRINT)
            self.assertEqual(call[call.index("--keychain") + 1], str(self.keychain))
            self.assertEqual("--options" in call, not call[-1].endswith(".dmg"))
            self.assertEqual("--entitlements" in call, call[-1].endswith(".app"))
        self.assertEqual(self.uploads(), [])

        with tarfile.open(self.signed) as image:
            shortcut = image.getmember("./Applications")
            self.assertTrue(shortcut.issym())
            self.assertEqual(shortcut.linkname, "/Applications")
            contents = "./DroverHand.app/Contents"
            with image.extractfile(f"{contents}/embedded.provisionprofile") as profile:
                self.assertEqual(profile.read(), self.profile.read_bytes())
            with image.extractfile(f"{contents}/_CodeSignature/CodeResources") as seal:
                entitlements = json.load(seal)["entitlements"]
        self.assertEqual(
            entitlements,
            {
                "com.apple.security.device.audio-input": True,
                "com.apple.application-identifier": APP_ID,
                "com.apple.developer.team-identifier": TEAM,
                "keychain-access-groups": [APP_ID],
            },
        )

    def test_the_candidate_stays_unsigned(self):
        before = self.files(self.candidate)
        self.assert_passes(self.sign())
        self.assertEqual(before, self.files(self.candidate))

    def test_pending_reviews_close_signing_and_notarization(self):
        self.assert_passes(self.sign())
        review = self.reopen_reviews()
        self.assert_refused(self.notarize(), review)
        self.assertEqual(self.uploads(), [])
        self.log.write_text("")
        shutil.rmtree(self.output)
        self.assert_not_signed(review)

    def test_an_ios_review_does_not_open_the_mac_slices(self):
        path = self.apple / "notices/preview-approvals.json"
        pins = json.loads(path.read_text())["previews"]
        for mac in (pins["ios"], "0" * 64, None):
            with self.subTest(mac=mac):
                path.write_text(json.dumps({"previews": {**pins, "mac": mac}}))
                self.assert_not_signed("Review changed mac preview inputs")
        path.unlink()
        self.assert_not_signed("Review changed mac preview inputs")

    def test_signing_stays_closed_without_the_audited_slice_check(self):
        self.remove_slice_check()
        self.assert_not_signed("audited slices")

    def test_unsuitable_profiles_are_refused_before_signing(self):
        cases = {
            "the retired desktop app": (dict(entitlements={"com.apple.application-identifier": f"{PREFIX}.com.forresttechnologies.drover.client"}), "explicit App ID"),
            "a wildcard": (dict(entitlements={"com.apple.application-identifier": f"{PREFIX}.*"}), "explicit App ID"),
            "no prefix": (dict(ApplicationIdentifierPrefix=[]), "exactly one App ID prefix"),
            "another team": (dict(TeamIdentifier=["OTHERSAMPL"]), "different team"),
            "another platform": (dict(Platform=["iOS"]), "for OSX"),
            "not Developer ID": (dict(drop=["ProvisionsAllDevices"]), "Developer ID profile"),
            "named devices": (dict(ProvisionedDevices=["sample"]), "Developer ID profile"),
            "debugging": (dict(entitlements={"com.apple.security.get-task-allow": True}), "get-task-allow"),
            "expired": (dict(ExpirationDate=datetime(2020, 1, 1)), "expired"),
            "another Keychain group": (dict(entitlements={"keychain-access-groups": [f"{PREFIX}.other"]}), "Keychain access group"),
            "another certificate": (dict(DeveloperCertificates=[b"other"]), "not in the provisioning profile"),
        }
        for name, (changes, message) in cases.items():
            with self.subTest(name):
                self.write_profile(**changes)
                self.assert_not_signed(message)

    def test_unsuitable_identities_are_refused_before_signing(self):
        for listing, message in (
            ("     0 valid identities found\n", "does not hold"),
            (self.listing("Apple Distribution"), "Developer ID Application"),
            (self.listing(team="OTHERSAMPL"), "different teams"),
        ):
            with self.subTest(message):
                self.state["identities"] = listing
                self.assert_not_signed(message)
        ad_hoc = self.run_tool(
            self.tools / "sign-catalyst.sh", "0.1.0", self.candidate, self.profile, "-", self.keychain, self.output
        )
        self.assert_refused(ad_hoc, "SHA-1 fingerprint")
        self.assertEqual(self.signatures(), [])

    def test_missing_or_ambiguous_certificate_is_refused_before_signing(self):
        record = self.state["certificates"]
        for records in ("", record * 2, record.replace(FINGERPRINT, "B" * 40)):
            with self.subTest(records):
                self.state["certificates"] = records
                self.assert_not_signed("Cannot uniquely identify")

    def test_unexpected_payloads_are_refused_before_signing(self):
        contents = self.app / "Contents"

        def add(relative, data=MACHO):
            def change():
                path = contents / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            return change

        def loosen_entitlements():
            path = self.candidate / "Catalyst.entitlements"
            path.write_bytes(plistlib.dumps({**plistlib.loads(path.read_bytes()), "com.apple.security.cs.allow-jit": True}))

        cases = {
            "loose code": (add("Resources/extra.dylib"), "unexpected code"),
            "another program in the desktop helper": (add("Resources/Desktop/packages/bin/tool"), "unexpected code in the desktop helper"),
            "another library in the desktop helper": (add("Resources/Desktop/packages/more.so"), "unexpected code in the desktop helper"),
            "a link in the desktop helper": (
                lambda: (contents / "Resources/Desktop/packages/link.py").symlink_to("/tmp/other.py"),
                "must hold no links",
            ),
            "no desktop helper": (lambda: (contents / "Resources/Desktop/DroverHandDesktop").unlink(), "Missing or unexpected code in the desktop helper: DroverHandDesktop"),
            "an unlisted Python package": (add("Resources/Desktop/packages/more-2.dist-info/METADATA", b"Name: more\n"), "outside licenses/allowed.json"),
            "changed Python in the desktop helper": (add("Resources/Desktop/drover/connector_cli/loop.py", b"other"), "another version: drover/connector_cli/loop.py"),
            "a changed driver pin in the desktop helper": (add("Resources/Desktop/drover/desktop_screen/driver.json", b"{}"), "another version: drover/desktop_screen/driver.json"),
            "more Python in the desktop helper": (add("Resources/Desktop/drover/more.py", b"other"), "another version: drover/more.py"),
            "a module beside the desktop helper": (add("Resources/Desktop/ssl.py", b"other"), "another version: ssl.py"),
            "missing Python in the desktop helper": (lambda: (contents / "Resources/Desktop/helper.py").unlink(), "another version: helper.py"),
            "code inside a framework": (add("Frameworks/React.framework/helper"), "unexpected code"),
            "an extra framework": (add("Frameworks/Other.framework/note.txt", b"x"), "unexpected items in Frameworks"),
            "a changed framework": (add("Frameworks/React.framework/React", MACHO + b"x"), f"audited {CATALYST_SLICE} slice"),
            "a profile": (add("embedded.provisionprofile", b"x"), "must not carry a provisioning profile"),
            "a weaker runtime": (loosen_entitlements, "must match the planned signing input"),
            "another version": (lambda: write_info_plist(contents / "Info.plist", "0.2.0"), "Expected marketing version"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.write_candidate()
                change()
                self.assert_not_signed(message)
        self.write_candidate()
        self.assert_not_signed("must be Mac Catalyst", FAKE_PLATFORM="IOS")

    def test_a_signature_that_fails_the_final_check_leaves_no_disk_image(self):
        for key, value, message in (
            ("team", "OTHERSAMPL", "not signed by the provisioning profile's team"),
            ("leaf", "other certificate", "not in the provisioning profile"),
            ("extraEntitlements", {"com.apple.security.cs.allow-jit": True}, "unexpected signing entitlements"),
        ):
            with self.subTest(key):
                original, self.state[key] = self.state[key], value
                self.assert_refused(self.sign(), message)
                self.assertFalse(self.output.exists())
                self.state[key] = original

    # Notarization

    def test_notarizes_staples_and_checks_gatekeeper(self):
        self.assert_passes(self.sign())
        before = self.signed.read_bytes()
        self.assert_passes(self.notarize())
        self.assertEqual(self.signed.read_bytes(), before)
        self.assertTrue(self.notarized.read_bytes().endswith(b"STAPLED"))
        digest = hashlib.sha256(self.notarized.read_bytes()).hexdigest()
        self.assertEqual(Path(f"{self.notarized}.sha256").read_text(), f"{digest}  {self.notarized.name}\n")
        steps = [call[:2] for call in self.calls("xcrun")]
        self.assertEqual(steps, [["notarytool", "submit"], ["stapler", "staple"], ["stapler", "validate"]])
        upload = self.uploads()[0]
        self.assertEqual(Path(upload[2]).name, self.notarized.name)
        self.assertEqual(upload[upload.index("--keychain-profile") + 1], NOTARY)
        self.assertEqual(self.calls("spctl")[0][0], "--assess")

    def test_a_rejected_disk_image_is_not_stapled_or_kept(self):
        self.assert_passes(self.sign())
        self.state["notary"] = "Invalid"
        self.assert_refused(self.notarize(), "did not accept")
        self.assertEqual([call[:2] for call in self.calls("xcrun")], [["notarytool", "submit"], ["notarytool", "log"]])
        self.assertFalse(self.notarized.exists())

    def test_a_disk_image_that_fails_a_check_is_never_uploaded(self):
        self.assert_passes(self.sign())
        signed = self.signed.read_bytes()
        self.signed.write_bytes(signed.replace(b"SIGNED", b""))
        self.assert_refused(self.notarize(), "not signed at all")
        self.signed.write_bytes(signed)
        self.state["team"] = "OTHERSAMPL"
        self.assert_refused(self.notarize(), "not signed by the provisioning profile's team")
        self.assertEqual(self.uploads(), [])
        self.assertFalse(self.notarized.exists())

    # Release entry point

    def release(self, *extra, **env):
        return self.run_tool(
            self.tools / "release-catalyst.sh",
            "0.1.0", self.profile, FINGERPRINT, self.keychain, self.output, *extra, **env,
        )

    def stub_build(self):
        self.stub_packager("package-catalyst.sh", self.candidate, '*"/build/catalyst-release 0.1.0"')

    def test_the_release_uploads_only_when_given_a_notary_profile(self):
        self.stub_build()
        self.assert_passes(self.release())
        self.assertEqual(self.uploads(), [])
        self.assertEqual([path.name for path in self.output.iterdir()], [self.signed.name])
        self.assert_passes(self.release(NOTARY))
        self.assertEqual(len(self.uploads()), 1)
        self.assertTrue(self.notarized.is_file())

    def test_the_release_stops_before_building_when_a_gate_is_open(self):
        self.stub_build()
        self.assert_refused(self.release(NOTARY, FAKE_XCODE="27.2"), "Xcode 27.3 is required")
        self.assert_refused(self.release(NOTARY, DROVER_APPLE_SDK=str(self.root / "absent")), "core.tar.gz is missing")
        review = self.reopen_reviews()
        self.assert_refused(self.release(NOTARY), review)
        for name in ("build", "security", "codesign", "hdiutil", "xcrun"):
            self.assertEqual(self.calls(name), [], name)


if __name__ == "__main__":
    unittest.main()
