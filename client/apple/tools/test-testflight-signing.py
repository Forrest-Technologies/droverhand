#!/usr/bin/env python3
"""Exercise TestFlight signing with synthetic inputs and stand-ins. See signing_fixtures.py."""
from __future__ import annotations

import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from signing_fixtures import FINGERPRINT, FRAMEWORKS, MACHO, PREFIX, TEAM, SigningCase


IDENTITY = "ai.droverhand.client"
APP_ID = f"{PREFIX}.{IDENTITY}"
PROJECT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
PUSH = {"DROVER_APPLE_EXPO_PROJECT_ID": PROJECT, "DROVER_APPLE_APS_ENVIRONMENT": "production"}


class TestFlightSigningTest(SigningCase):
    identity_kind = "Apple Distribution"
    fake_platform = "IOS"

    def setUp(self):
        super().setUp()
        self.ipa = self.output / "drover-ios-0.1.0-7.ipa"
        self.app = self.apple / "build" / "testflight" / "DroverHand.app"
        self.write_profile()
        self.write_app()

    # Fixtures

    def write_profile(self, **changes):
        self.write_profile_document(
            {"Platform": ["iOS"]},
            {
                "application-identifier": APP_ID,
                "com.apple.developer.team-identifier": TEAM,
                "keychain-access-groups": [f"{PREFIX}.*", "com.apple.token"],
                "get-task-allow": False,
                "beta-reports-active": True,
            },
            **changes,
        )

    def write_app(self, *, push=False):
        shutil.rmtree(self.app.parent, ignore_errors=True)
        self.app.mkdir(parents=True)
        info = plistlib.loads((self.apple / "Info.production.plist").read_bytes())
        info.update(
            CFBundleVersion="7",
            CFBundleSupportedPlatforms=["iPhoneOS"],
            CFBundleIcons={"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}},
        )
        entitlements = plistlib.loads((self.apple / "Release.entitlements").read_bytes())
        if push:
            info["DroverExpoProjectId"] = PROJECT
            entitlements["aps-environment"] = "production"
        (self.app / "Info.plist").write_bytes(plistlib.dumps(info))
        (self.app.parent / "Release.entitlements").write_bytes(plistlib.dumps(entitlements))
        (self.app / "DroverHand").write_bytes(MACHO)
        (self.app / "DroverHand").chmod(0o755)
        (self.app / "main.jsbundle").write_text("synthetic bundle")
        (self.app / "Assets.car").write_text("synthetic assets")
        shutil.copy(self.notices["ios"], self.app / "THIRD-PARTY-NOTICES.txt")
        shutil.copy(self.apple / "PrivacyInfo.xcprivacy", self.app)
        for name in FRAMEWORKS:
            self.write_framework(self.app / "Frameworks", name)

    def sign(self, **env):
        return self.run_tool(
            self.tools / "sign-testflight.sh",
            "0.1.0", "7", self.profile, FINGERPRINT, self.keychain, self.output, **env,
        )

    def check(self, ipa=None):
        return self.run_tool(sys.executable, self.tools / "testflight_signing.py", "check", ipa or self.ipa)

    def unpack(self):
        target = self.root / "unpacked"
        shutil.rmtree(target, ignore_errors=True)
        subprocess.run(["ditto", "-x", "-k", self.ipa, target], check=True)
        return target / "Payload" / "DroverHand.app"

    def repack(self):
        self.ipa.unlink()
        source = self.root / "unpacked" / "Payload"
        subprocess.run(["ditto", "-c", "-k", "--norsrc", "--keepParent", source, self.ipa], check=True)

    def add_notification_extension(self):
        notice = self.app / "PlugIns/NotificationService.appex"
        notice.mkdir(parents=True)
        (notice / "Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleVersion="7", CFBundleShortVersionString="0.1.0", CFBundlePackageType="XPC!",
            UIRequiredDeviceCapabilities=["arm64"],
            CFBundleIdentifier=IDENTITY + ".NotificationService", CFBundleExecutable="NotificationService",
            NSExtension={"NSExtensionPointIdentifier": "com.apple.usernotifications.service",
                         "NSExtensionPrincipalClass": "DroverNotificationService"})))
        (notice / "NotificationService").write_bytes(MACHO)
        (notice / "NotificationService").chmod(0o755)
        return notice

    def test_notification_extension_requires_arm64_before_signing(self):
        path = self.add_notification_extension() / "Info.plist"
        info = plistlib.loads(path.read_bytes())
        del info["UIRequiredDeviceCapabilities"]
        path.write_bytes(plistlib.dumps(info))
        self.assert_not_signed("Notification service UIRequiredDeviceCapabilities must declare arm64")

    def test_notification_extension_shares_only_the_host_group(self):
        self.add_notification_extension()
        self.assert_refused(self.sign(), "DROVER_APPLE_NOTIFICATION_PROFILE")
        profile = plistlib.loads(self.profile.read_bytes())
        profile["Entitlements"]["application-identifier"] += ".NotificationService"
        path = self.root / "notice.mobileprovision"
        path.write_bytes(plistlib.dumps(profile))
        self.assert_passes(self.sign(DROVER_APPLE_NOTIFICATION_PROFILE=str(path)))
        self.assert_passes(self.check())
        signed = self.unpack() / "PlugIns/NotificationService.appex/_CodeSignature/CodeResources"
        self.assertEqual(json.loads(signed.read_text())["entitlements"]["keychain-access-groups"], [APP_ID])

    # Signing

    def test_signs_frameworks_before_the_app_and_writes_a_checked_ipa(self):
        self.assert_passes(self.sign())
        signed = self.signatures()
        self.assertEqual(
            [Path(call[-1]).name for call in signed],
            ["React.framework", "ReactNativeDependencies.framework", "hermesvm.framework", "DroverHand.app"],
        )
        for call in signed:
            self.assertEqual(call[call.index("--sign") + 1], FINGERPRINT)
            self.assertEqual(call[call.index("--keychain") + 1], str(self.keychain))
            self.assertIn("--timestamp=none", call)
            self.assertNotIn("--deep", call)
            self.assertEqual("--entitlements" in call, call[-1].endswith(".app"))
        digest = hashlib.sha256(self.ipa.read_bytes()).hexdigest()
        self.assertEqual(Path(f"{self.ipa}.sha256").read_text(), f"{digest}  {self.ipa.name}\n")
        self.assert_passes(self.check())

        app = self.unpack()
        self.assertEqual((app / "embedded.mobileprovision").read_bytes(), self.profile.read_bytes())
        self.assertEqual(
            json.loads((app / "_CodeSignature" / "CodeResources").read_text())["entitlements"],
            {
                "application-identifier": APP_ID,
                "com.apple.developer.team-identifier": TEAM,
                "keychain-access-groups": [APP_ID],
                "get-task-allow": False,
                "beta-reports-active": True,
            },
        )
        info = plistlib.loads((app / "Info.plist").read_bytes())
        self.assertEqual(info["DTSDKName"], "iphoneos27.3")
        self.assertEqual(info["DTXcode"], "2730")
        self.assertNotIn("DroverExpoProjectId", info)

    def test_the_staging_app_stays_unsigned(self):
        before = self.files(self.app)
        self.assert_passes(self.sign())
        self.assertEqual(before, self.files(self.app))

    def test_pending_reviews_close_signing_and_checking(self):
        self.assert_passes(self.sign())
        review = self.reopen_reviews()
        self.assert_refused(self.check(), review)
        self.log.write_text("")
        shutil.rmtree(self.output)
        self.assert_not_signed(review)

    def test_signing_stays_closed_without_the_audited_slice_check(self):
        self.remove_slice_check()
        self.assert_not_signed("audited slices")

    def test_a_framework_outside_the_audit_is_refused(self):
        (self.app / "Frameworks/React.framework/React").write_bytes(MACHO + b"changed")
        self.assert_not_signed("differs from the audited ios-arm64 slice")

    def test_missing_arm64_capability_is_refused_before_signing(self):
        path = self.app / "Info.plist"
        info = plistlib.loads(path.read_bytes())
        self.assertEqual(info.pop("UIRequiredDeviceCapabilities"), ["arm64"])
        path.write_bytes(plistlib.dumps(info))
        self.assert_not_signed("UIRequiredDeviceCapabilities must declare arm64")

    def test_unsuitable_profiles_are_refused_before_signing(self):
        cases = {
            "another app": (dict(entitlements={"application-identifier": f"{PREFIX}.com.forresttechnologies.drover.client"}), "explicit App ID"),
            "a wildcard": (dict(entitlements={"application-identifier": f"{PREFIX}.*"}), "explicit App ID"),
            "another prefix": (dict(ApplicationIdentifierPrefix=["OTHERSAMPL"]), "explicit App ID"),
            "another entitlement team": (dict(entitlements={"com.apple.developer.team-identifier": "OTHERSAMPL"}), "different team"),
            "two teams": (dict(TeamIdentifier=[TEAM, "OTHERSAMPL"]), "exactly one team"),
            "ad hoc": (dict(ProvisionedDevices=["sample"]), "not ad hoc or enterprise"),
            "enterprise": (dict(ProvisionsAllDevices=True), "not ad hoc or enterprise"),
            "development": (dict(entitlements={"get-task-allow": True}), "get-task-allow"),
            "no TestFlight": (dict(drop=["beta-reports-active"]), "beta-reports-active"),
            "another platform": (dict(Platform=["tvOS"]), "for iOS"),
            "expired": (dict(ExpirationDate=datetime(2020, 1, 1)), "expired"),
            "another Keychain group": (dict(entitlements={"keychain-access-groups": [f"{APP_ID}.dev"]}), "Keychain access group"),
            "another certificate": (dict(DeveloperCertificates=[b"other"]), "not in the provisioning profile"),
        }
        for name, (changes, message) in cases.items():
            with self.subTest(name):
                self.write_profile(**changes)
                self.assert_not_signed(message)
        self.profile.write_text("not a profile")
        self.assert_not_signed("could not be parsed")

    def test_unsuitable_identities_are_refused_before_signing(self):
        cases = {
            "absent": ("     0 valid identities found\n", "does not hold"),
            "development": (self.listing("Apple Development"), "Apple Distribution"),
            "another team": (self.listing(team="OTHERSAMPL"), "different teams"),
        }
        for name, (listing, message) in cases.items():
            with self.subTest(name):
                self.state["identities"] = listing
                self.assert_not_signed(message)

    def test_unexpected_payloads_are_refused_before_signing(self):
        def add(relative, data=MACHO):
            def change():
                path = self.app / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            return change

        cases = {
            "loose code": (add("extra.dylib"), "unexpected code"),
            "a plug-in": (add("PlugIns/Sample.appex/Sample"), "unexpected items in PlugIns"),
            "code inside a framework": (add("Frameworks/React.framework/helper"), "unexpected code"),
            "an extra framework": (add("Frameworks/Other.framework/note.txt", b"x"), "unexpected items in Frameworks"),
            "a link": (lambda: (self.app / "link").symlink_to("main.jsbundle"), "symbolic links"),
            "a profile": (add("embedded.mobileprovision", b"x"), "signing payload is present"),
            "another bundle": (lambda: self.edit_info(CFBundleIdentifier=f"{IDENTITY}.dev"), "bundle identifier"),
            "another build": (lambda: self.edit_info(CFBundleVersion="8"), "Expected build 7"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.write_app()
                change()
                self.assert_not_signed(message)
        self.write_app()
        for key, value, message in (
            ("FAKE_ARCHES", "x86_64 arm64", "only arm64"),
            ("FAKE_PLATFORM", "IOSSIMULATOR", "not built for iOS devices"),
            ("FAKE_BUILT_SDK", "26.0", "different iOS SDK"),
        ):
            with self.subTest(key):
                self.assert_not_signed(message, **{key: value})

    def edit_info(self, app=None, **changes):
        path = (app or self.app) / "Info.plist"
        path.write_bytes(plistlib.dumps({**plistlib.loads(path.read_bytes()), **changes}))

    # Push

    def test_push_needs_the_package_the_configuration_and_the_profile_to_agree(self):
        self.write_app(push=True)
        self.assert_not_signed("leaves Expo push unconfigured")
        self.assert_not_signed("no production aps-environment", **PUSH)
        self.write_profile(entitlements={"aps-environment": "development"})
        self.assert_not_signed("no production aps-environment", **PUSH)
        self.write_profile(entitlements={"aps-environment": "production"})
        other = self.root / "other.mobileprovision"
        other.write_bytes(self.profile.read_bytes() + b"\n")
        self.assert_not_signed(
            "different provisioning profile", **PUSH, DROVER_APPLE_PROVISIONING_PROFILE=str(other)
        )
        self.write_app()
        self.assert_not_signed("must match the opted-in", **PUSH)

    def test_opted_in_push_is_signed_and_checked(self):
        self.write_app(push=True)
        self.write_profile(entitlements={"aps-environment": "production"})
        self.assert_passes(self.sign(**PUSH, DROVER_APPLE_PROVISIONING_PROFILE=str(self.profile)))
        result = self.check()
        self.assert_passes(result)
        self.assertIn("push on", result.stdout)
        signed = json.loads((self.unpack() / "_CodeSignature" / "CodeResources").read_text())
        self.assertEqual(signed["entitlements"]["aps-environment"], "production")

    def test_a_push_capable_profile_does_not_turn_push_on(self):
        self.write_profile(entitlements={"aps-environment": "production"})
        self.assert_passes(self.sign())
        signed = json.loads((self.unpack() / "_CodeSignature" / "CodeResources").read_text())
        self.assertNotIn("aps-environment", signed["entitlements"])

    # Finished IPA

    def test_a_signature_that_fails_the_final_check_leaves_no_ipa(self):
        cases = (
            ("team", "OTHERSAMPL", "not signed by the provisioning profile's team"),
            ("leaf", "other certificate", "not in the provisioning profile"),
            ("extraEntitlements", {"aps-environment": "production"}, "unexpected signing entitlements"),
            ("extraEntitlements", {"get-task-allow": True}, "unexpected signing entitlements"),
        )
        for key, value, message in cases:
            with self.subTest(message=message, value=value):
                original, self.state[key] = self.state[key], value
                self.assert_refused(self.sign(), message)
                self.assertFalse(self.output.exists())
                self.state[key] = original

    def test_a_changed_ipa_is_refused(self):
        def edit_framework_signature(app):
            path = app / "Frameworks" / "React.framework" / "_CodeSignature" / "CodeResources"
            path.write_text(json.dumps({"entitlements": {"get-task-allow": True}}))

        cases = {
            "an unsigned framework": (lambda app: shutil.rmtree(app / "Frameworks/hermesvm.framework/_CodeSignature"), "hermesvm.framework is not signed"),
            "framework entitlements": (edit_framework_signature, "React.framework has missing or unexpected"),
            "no profile": (lambda app: (app / "embedded.mobileprovision").unlink(), "one provisioning profile"),
            "a second profile": (lambda app: shutil.copy(self.profile, app / "Frameworks/React.framework/embedded.mobileprovision"), "one provisioning profile"),
            "push without an entitlement": (lambda app: self.edit_info(app, DroverExpoProjectId=PROJECT), "no production aps-environment"),
            "another version": (lambda app: self.edit_info(app, CFBundleVersion="8"), "does not match its app version"),
            "no SDK record": (lambda app: self.edit_info(app, DTSDKName=""), "Xcode and SDK"),
            "a managed assembly": (lambda app: (app / "Sample.dll").write_text("x"), ".NET assembly"),
            "a file outside the app": (lambda app: (app.parent / "Other.txt").write_text("x"), "Unexpected IPA entry"),
        }
        self.assert_passes(self.sign())
        original = self.ipa.read_bytes()
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.ipa.write_bytes(original)
                change(self.unpack())
                self.repack()
                self.assert_refused(self.check(), message)

    def test_an_ipa_cannot_write_outside_its_payload(self):
        self.assert_passes(self.sign())
        with zipfile.ZipFile(self.ipa, "a") as archive:
            archive.writestr("Payload/DroverHand.app/../../escape", "x")
        self.assert_refused(self.check(), "Unexpected IPA entry")

    # Release entry point

    def release(self, **env):
        return self.run_tool(
            self.tools / "release-testflight.sh", "0.1.0", "7", self.profile, FINGERPRINT, self.keychain, self.output, **env
        )

    def write_widget(self):
        widget = self.app / "PlugIns" / "RunWidget.appex"
        widget.mkdir(parents=True)
        info = plistlib.loads((self.app / "Info.plist").read_bytes())
        info["NSSupportsLiveActivities"] = True
        (self.app / "Info.plist").write_bytes(plistlib.dumps(info))
        extension = {
            "CFBundleIdentifier": f"{IDENTITY}.RunWidget",
            "CFBundleExecutable": "RunWidget",
            "CFBundleVersion": info["CFBundleVersion"],
            "CFBundleShortVersionString": info["CFBundleShortVersionString"],
            "CFBundleSupportedPlatforms": info["CFBundleSupportedPlatforms"],
            "NSExtension": {"NSExtensionPointIdentifier": "com.apple.widgetkit-extension"},
        }
        (widget / "Info.plist").write_bytes(plistlib.dumps(extension))
        (widget / "RunWidget").write_bytes(MACHO)
        (widget / "RunWidget").chmod(0o755)
        self.widget_profile = self.root / "widget.profile"
        self.write_profile_document(
            {"Platform": ["iOS"]},
            {
                "application-identifier": f"{APP_ID}.RunWidget",
                "com.apple.developer.team-identifier": TEAM,
                "get-task-allow": False,
                "beta-reports-active": True,
            },
        )
        self.widget_profile.write_bytes(self.profile.read_bytes())
        self.write_profile()

    def test_opted_in_widget_is_signed_inside_out_and_checked(self):
        self.write_widget()
        self.assert_passes(self.sign(DROVER_APPLE_RUN_WIDGET_PROFILE=str(self.widget_profile)))
        signed = self.signatures()
        self.assertEqual(
            [Path(call[-1]).name for call in signed],
            ["RunWidget.appex", "React.framework", "ReactNativeDependencies.framework", "hermesvm.framework", "DroverHand.app"],
        )
        result = self.check()
        self.assert_passes(result)
        self.assertIn("widget on", result.stdout)
        app = self.unpack()
        self.assertEqual((app / "PlugIns/RunWidget.appex/embedded.mobileprovision").read_bytes(), self.widget_profile.read_bytes())
        widget_ents = json.loads((app / "PlugIns/RunWidget.appex/_CodeSignature/CodeResources").read_text())["entitlements"]
        self.assertEqual(widget_ents["application-identifier"], f"{APP_ID}.RunWidget")
        self.assertNotIn("aps-environment", widget_ents)

    def test_widget_signing_refuses_a_missing_or_host_profile(self):
        self.write_widget()
        self.assert_not_signed("requires DROVER_APPLE_RUN_WIDGET_PROFILE")
        self.assert_not_signed("explicit App ID", DROVER_APPLE_RUN_WIDGET_PROFILE=str(self.profile))
        other = self.root / "other-widget.profile"
        other.write_bytes(self.widget_profile.read_bytes())
        self.write_app()
        self.write_widget()
        document = plistlib.loads(other.read_bytes())
        document["TeamIdentifier"] = ["OTHERSAMPL"]
        other.write_bytes(plistlib.dumps(document))
        self.assert_not_signed("different team", DROVER_APPLE_RUN_WIDGET_PROFILE=str(other))

    def test_default_signing_still_refuses_an_unsolicited_widget_profile(self):
        self.widget_profile = self.root / "widget.profile"
        self.widget_profile.write_bytes(self.profile.read_bytes())
        self.assert_not_signed("staging app has no RunWidget", DROVER_APPLE_RUN_WIDGET_PROFILE=str(self.widget_profile))

    def test_the_release_builds_signs_and_uploads_nothing(self):
        self.stub_packager("package-testflight.sh", self.app.parent, '"0.1.0 7"')
        self.assert_passes(self.release())
        self.assertEqual(
            sorted(path.name for path in self.output.iterdir()), [self.ipa.name, f"{self.ipa.name}.sha256"]
        )
        self.assert_passes(self.check())
        self.assertEqual([call for call in self.calls("xcrun") if call[0] != "--sdk"], [])
        self.assertEqual(self.calls("curl"), [])

    def test_the_release_stops_before_building_when_a_gate_is_open(self):
        self.stub_packager("package-testflight.sh", self.app.parent, '"0.1.0 7"')
        self.assert_refused(self.release(FAKE_XCODE="27.2"), "Xcode 27.3 is required, found Xcode 27.2")
        (self.sdk / "core.tar.gz").write_text("changed")
        (self.sdk / "hermes.tar.gz").unlink()
        result = self.release()
        self.assert_refused(result, "core.tar.gz does not match frameworks.sha256")
        self.assert_refused(result, "hermes.tar.gz is missing")
        self.assert_refused(result, "TestFlight distribution is closed")
        review = self.reopen_reviews()
        self.assert_refused(self.release(), review)
        for name in ("build", "security", "codesign"):
            self.assertEqual(self.calls(name), [], name)


if __name__ == "__main__":
    unittest.main()
