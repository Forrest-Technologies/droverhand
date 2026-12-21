#!/usr/bin/env python3
"""Hold the Apple TestFlight packaging rules without signing or launching."""
from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import sys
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
PUSH_ENV = (
    "DROVER_APPLE_EXPO_PROJECT_ID",
    "DROVER_APPLE_APS_ENVIRONMENT",
    "DROVER_APPLE_PROVISIONING_PROFILE",
)
SAMPLE_PROJECT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
TEAM = "TEAMSAMPLE"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def push_config():
    return load_module("apple_push_config", APPLE / "tools" / "apple_push_config.py")


def clear_push_env():
    saved = {name: os.environ.pop(name) for name in PUSH_ENV if name in os.environ}
    return saved


def restore_push_env(saved: dict[str, str]):
    for name in PUSH_ENV:
        os.environ.pop(name, None)
    os.environ.update(saved)


def profile_blob(*, identity: str, aps: str | None, groups: list[str], get_task_allow: bool = False) -> bytes:
    entitlements = {
        "application-identifier": f"{TEAM}.{identity}",
        "com.apple.developer.team-identifier": TEAM,
        "get-task-allow": get_task_allow,
        "keychain-access-groups": groups,
    }
    if aps is not None:
        entitlements["aps-environment"] = aps
    payload = {
        "ApplicationIdentifierPrefix": [TEAM],
        "TeamIdentifier": [TEAM],
        "Entitlements": entitlements,
    }
    xml = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
    return b"cms-prefix" + xml + b"cms-suffix"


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
        self.assertIn("iossimulator-arm64", BUILD)
        self.assertIn("DROVER_APPLE_RUN_WIDGET_PROFILE", BUILD)
        self.assertIn("Mac Catalyst does not package RunWidget", BUILD)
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
        self.assertIn("DROVER_APPLE_RUN_WIDGET_PROFILE", PACKAGE)
        self.assertIn("run_widget.py", PACKAGE)
        self.assertIn("sdk/hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework", PACKAGE)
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
        self.assertIn("apple_push_config.py", PACKAGE)
        self.assertIn("DROVER_APPLE_EXPO_PROJECT_ID", (APPLE / "tools" / "apple_push_config.py").read_text())
        self.assertNotIn("DROVER_APPLE_EXPO_PROJECT_ID", BUILD)
        self.assertNotIn("push.production.properties", BUILD)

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


class PushConfigTest(unittest.TestCase):
    def setUp(self):
        self.saved = clear_push_env()
        self.push = push_config()

    def tearDown(self):
        restore_push_env(self.saved)

    def test_default_config_stays_unconfigured(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "push.production.properties"
            config = self.push.load_push_config(properties=missing)
        self.assertFalse(config.configured)
        self.assertEqual(config.project_id, "")
        self.assertIsNone(config.profile_path)
        planned = self.push.planned_entitlements(config)
        self.assertNotIn("aps-environment", planned)
        self.assertEqual(planned["keychain-access-groups"], ["$(AppIdentifierPrefix)ai.droverhand.client"])

    def test_complete_production_pair_is_accepted(self):
        os.environ["DROVER_APPLE_EXPO_PROJECT_ID"] = SAMPLE_PROJECT
        os.environ["DROVER_APPLE_APS_ENVIRONMENT"] = "production"
        with tempfile.TemporaryDirectory() as directory:
            config = self.push.load_push_config(properties=Path(directory) / "missing.properties")
        self.assertTrue(config.configured)
        self.assertEqual(config.project_id, SAMPLE_PROJECT)
        self.assertEqual(self.push.planned_entitlements(config)["aps-environment"], "production")

    def test_partial_or_malformed_config_fails_closed(self):
        cases = [
            {"DROVER_APPLE_EXPO_PROJECT_ID": SAMPLE_PROJECT},
            {"DROVER_APPLE_APS_ENVIRONMENT": "production"},
            {"DROVER_APPLE_PROVISIONING_PROFILE": "/tmp/missing.mobileprovision"},
            {
                "DROVER_APPLE_EXPO_PROJECT_ID": "not-a-uuid",
                "DROVER_APPLE_APS_ENVIRONMENT": "production",
            },
            {
                "DROVER_APPLE_EXPO_PROJECT_ID": SAMPLE_PROJECT,
                "DROVER_APPLE_APS_ENVIRONMENT": "development",
            },
        ]
        for values in cases:
            clear_push_env()
            os.environ.update(values)
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(SystemExit):
                    self.push.load_push_config(properties=Path(directory) / "missing.properties")

    def test_properties_file_and_environment_must_agree(self):
        os.environ["DROVER_APPLE_EXPO_PROJECT_ID"] = SAMPLE_PROJECT
        os.environ["DROVER_APPLE_APS_ENVIRONMENT"] = "production"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "push.production.properties"
            path.write_text(
                "expoProjectId=bbbbbbbb-cccc-dddd-eeee-ffffffffffff\napsEnvironment=production\n"
            )
            with self.assertRaises(SystemExit):
                self.push.load_push_config(properties=path)

    def test_credential_keys_and_values_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "push.production.properties"
            path.write_text("expoAccessToken=secret\n")
            with self.assertRaises(SystemExit):
                self.push.load_push_config(properties=path)
            path.write_text(
                f"expoProjectId={SAMPLE_PROJECT}\napsEnvironment=production\n"
                "provisioningProfile=ExpoPushToken[sample]\n"
            )
            with self.assertRaises(SystemExit):
                self.push.load_push_config(properties=path)

    def test_matching_production_profile_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "appstore.mobileprovision"
            profile.write_bytes(
                profile_blob(
                    identity="ai.droverhand.client",
                    aps="production",
                    groups=[f"{TEAM}.ai.droverhand.client"],
                )
            )
            os.environ["DROVER_APPLE_EXPO_PROJECT_ID"] = SAMPLE_PROJECT
            os.environ["DROVER_APPLE_APS_ENVIRONMENT"] = "production"
            os.environ["DROVER_APPLE_PROVISIONING_PROFILE"] = str(profile)
            config = self.push.load_push_config(properties=Path(directory) / "missing.properties")
            self.assertEqual(config.profile_path, profile)

    def test_mismatched_profiles_fail_closed(self):
        fixtures = [
            profile_blob(
                identity="ai.droverhand.client.dev",
                aps="production",
                groups=[f"{TEAM}.ai.droverhand.client"],
            ),
            profile_blob(
                identity="ai.droverhand.client",
                aps="development",
                groups=[f"{TEAM}.ai.droverhand.client"],
            ),
            profile_blob(
                identity="ai.droverhand.client",
                aps="production",
                groups=[f"{TEAM}.ai.droverhand.client.dev"],
            ),
            profile_blob(
                identity="ai.droverhand.client",
                aps="production",
                groups=[f"{TEAM}.ai.droverhand.client"],
                get_task_allow=True,
            ),
            b"not-a-profile",
        ]
        for blob in fixtures:
            clear_push_env()
            with tempfile.TemporaryDirectory() as directory:
                profile = Path(directory) / "candidate.mobileprovision"
                profile.write_bytes(blob)
                os.environ["DROVER_APPLE_EXPO_PROJECT_ID"] = SAMPLE_PROJECT
                os.environ["DROVER_APPLE_APS_ENVIRONMENT"] = "production"
                os.environ["DROVER_APPLE_PROVISIONING_PROFILE"] = str(profile)
                with self.assertRaises(SystemExit):
                    self.push.load_push_config(properties=Path(directory) / "missing.properties")

    def test_apply_writes_uuid_only_when_opted_in(self):
        with tempfile.TemporaryDirectory() as directory:
            info_path = Path(directory) / "Info.plist"
            entitlements_path = Path(directory) / "Release.entitlements"
            info_path.write_bytes((APPLE / "Info.production.plist").read_bytes())
            unconfigured = self.push.PushConfig(False, "", "", None)
            self.push.apply_packaging(info_path, entitlements_path, unconfigured)
            info = plistlib.loads(info_path.read_bytes())
            planned = plistlib.loads(entitlements_path.read_bytes())
            self.assertNotIn("DroverExpoProjectId", info)
            self.assertNotIn("aps-environment", planned)

            info_path.write_bytes((APPLE / "Info.production.plist").read_bytes())
            configured = self.push.PushConfig(True, SAMPLE_PROJECT, "production", None)
            self.push.apply_packaging(info_path, entitlements_path, configured)
            info = plistlib.loads(info_path.read_bytes())
            planned = plistlib.loads(entitlements_path.read_bytes())
            self.assertEqual(info["DroverExpoProjectId"], SAMPLE_PROJECT)
            self.assertEqual(planned["aps-environment"], "production")
            self.assertEqual(planned["keychain-access-groups"], ["$(AppIdentifierPrefix)ai.droverhand.client"])

    def test_committed_defaults_and_license_gates_stay_closed(self):
        self.assertNotIn("DroverExpoProjectId", PROD_PLIST)
        self.assertNotIn("aps-environment", (APPLE / "Release.entitlements").read_text())
        self.assertIs(PENDING["grantsApproval"], False)
        self.assertGreaterEqual(len(PENDING["items"]), 1)
        self.assertIn("failed closed", PREFLIGHT)
        self.assertIn('open_reviews("ios")', PREFLIGHT)
        self.assertNotIn("licenses/allowed.json", (APPLE / "tools" / "apple_push_config.py").read_text())
        ignore = (APPLE / ".gitignore").read_text()
        self.assertIn("push.production.properties", ignore)
        self.assertIn("*.mobileprovision", ignore)


if __name__ == "__main__":
    unittest.main()
