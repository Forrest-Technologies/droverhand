#!/usr/bin/env python3
"""Hold the Apple TestFlight packaging rules without signing or launching."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


APPLE = Path(__file__).resolve().parents[1]
CLIENT = APPLE.parent
REPO = CLIENT.parent
DEV_PLIST = (APPLE / "Info.plist").read_text()
PROD_PLIST = (APPLE / "Info.production.plist").read_text()
BUILD = (APPLE / "tools" / "build.sh").read_text()
PACKAGE = (APPLE / "tools" / "package-testflight.sh").read_text()
PREFLIGHT = (APPLE / "tools" / "preflight-distribution.py").read_text()
VERIFY_DEV = (APPLE / "tools" / "verify-payload.py").read_text()
PENDING = json.loads((APPLE / "notices" / "pending-reviews.json").read_text())


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PackagingRulesTest(unittest.TestCase):
    def test_development_identity_and_default_builds_stay_unchanged(self):
        self.assertIn("<string>ai.droverhand.client.dev</string>", DEV_PLIST)
        self.assertNotIn("<string>ai.droverhand.client</string>", DEV_PLIST)
        self.assertIn("DroverHand Dev", DEV_PLIST)
        self.assertIn('"$apple_root/Info.plist"', BUILD)
        self.assertIn("DroverHand Dev.app", BUILD)
        self.assertIn("iossimulator-arm64", BUILD)
        self.assertIn("maccatalyst-arm64", BUILD)
        self.assertNotIn("Info.production.plist", BUILD)
        self.assertNotIn("package-testflight", BUILD)
        self.assertIn("must stay unsigned", VERIFY_DEV)

    def test_production_plist_uses_the_release_identity(self):
        self.assertIn("<string>ai.droverhand.client</string>", PROD_PLIST)
        self.assertNotIn("ai.droverhand.client.dev", PROD_PLIST)
        self.assertIn("<string>DroverHand</string>", PROD_PLIST)
        self.assertNotIn("DroverHand Dev", PROD_PLIST)
        self.assertIn("NSMicrophoneUsageDescription", PROD_PLIST)
        self.assertNotIn("NSCameraUsageDescription", PROD_PLIST)
        self.assertNotIn("DroverExpoProjectId", PROD_PLIST)

    def test_production_packaging_is_explicit_and_unsigned(self):
        self.assertIn("Info.production.plist", PACKAGE)
        self.assertIn("index.apple.js --apple-host", PACKAGE)
        self.assertIn("--require-unsigned", PACKAGE)
        self.assertNotIn("codesign --force", PACKAGE)
        self.assertNotIn("IOS_CERTIFICATE", PACKAGE)
        self.assertNotIn("embedded.mobileprovision", PACKAGE)
        self.assertIn("sdk/local/hermesvm.xcframework", PACKAGE)
        self.assertNotIn("ditto \"$sdk\"", PACKAGE)

    def test_pending_reviews_grant_no_approval(self):
        self.assertIs(PENDING["grantsApproval"], False)
        self.assertEqual(PENDING["applicationId"], "ai.droverhand.client")
        self.assertGreaterEqual(len(PENDING["items"]), 1)
        self.assertIn("failed closed", PREFLIGHT)
        self.assertIn("grants no waiver", PREFLIGHT)

    def test_release_entitlements_are_a_later_signing_input(self):
        entitlements = (APPLE / "Release.entitlements").read_text()
        self.assertIn("$(AppIdentifierPrefix)ai.droverhand.client", entitlements)
        self.assertNotIn("aps-environment", entitlements)
        self.assertNotIn("Release.entitlements", BUILD)
        self.assertNotIn("Release.entitlements", PACKAGE)

    def test_upgrade_session_still_keys_off_the_production_identity(self):
        source = (APPLE / "UpgradeSession.mm").read_text()
        self.assertIn('DroverUpgradeProductionIdentity = @"ai.droverhand.client"', source)
        check = (APPLE / "tests" / "UpgradeSessionCheck.mm").read_text()
        self.assertIn("development identity never migrates", check)

    def test_version_inputs_are_validated(self):
        helpers = load_module("apple_release", APPLE / "tools" / "apple_release.py")
        helpers.require_version("0.1.0", "1")
        with self.assertRaises(SystemExit):
            helpers.require_version("dev", "1")
        with self.assertRaises(SystemExit):
            helpers.require_version("0.1.0", "0")

    def test_vendored_notice_hashes_match(self):
        helpers = load_module("apple_release", APPLE / "tools" / "apple_release.py")
        loaded = helpers.verify_vendored_texts()
        self.assertEqual(len(loaded), len(helpers.VENDORED_TEXTS))

    def test_react_native_packages_without_a_license_file_use_the_mit_text(self):
        helpers = load_module("apple_release", APPLE / "tools" / "apple_release.py")
        with tempfile.TemporaryDirectory() as directory:
            packages = Path(directory) / "js-packages.json"
            packages.write_text(json.dumps({"packages": ["node_modules/@react-native/asset-utils"]}))
            loaded = helpers.load_js_packages(packages)
        self.assertEqual(loaded[0]["key"], "node_modules/@react-native/asset-utils")
        self.assertEqual(loaded[0]["license"], "MIT")
        self.assertIn("Permission is hereby granted", loaded[0]["licenseText"])

    def test_dev_verifier_still_rejects_the_release_identifier(self):
        self.assertIn('RELEASE = "ai.droverhand.client"', VERIFY_DEV)
        self.assertIn("Development host must not use the release identifier", VERIFY_DEV)

    def test_icon_source_is_the_brand_kit(self):
        icon = REPO / "assets/brandkit/03-platforms/ios/AppIcon.appiconset/AppIcon-1024.png"
        self.assertTrue(icon.is_file())
        self.assertIn("assets/brandkit/03-platforms/ios/AppIcon.appiconset", PACKAGE)

    def test_privacy_manifest_covers_upgrade_defaults_and_file_timestamps(self):
        privacy = (APPLE / "PrivacyInfo.xcprivacy").read_text()
        self.assertIn("NSPrivacyAccessedAPICategoryUserDefaults", privacy)
        self.assertIn("CA92.1", privacy)
        self.assertIn("NSPrivacyAccessedAPICategoryFileTimestamp", privacy)
        self.assertIn("C617.1", privacy)
        self.assertIn("<false/>", privacy)

    def test_preflight_refuses_an_empty_review_list_as_approval(self):
        helpers = load_module("apple_release", APPLE / "tools" / "apple_release.py")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pending-reviews.json"
            path.write_text(json.dumps({"grantsApproval": True, "applicationId": "ai.droverhand.client", "items": []}))
            original = helpers.NOTICES
            try:
                helpers.NOTICES = Path(directory)
                with self.assertRaises(SystemExit):
                    helpers.pending_reviews()
            finally:
                helpers.NOTICES = original


if __name__ == "__main__":
    unittest.main()
