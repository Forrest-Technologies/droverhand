#!/usr/bin/env python3
"""Hold RunWidget profile and packaging rules without signing or launching."""
from __future__ import annotations

import os
import plistlib
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_widget import (
    ENV_PROFILE,
    inspect_widget,
    profile_path_from_env,
    validate_widget_profile,
    widget_identity,
)


APPLE = Path(__file__).resolve().parents[1]
HOST = "ai.droverhand.client"
DEV = "ai.droverhand.client.dev"
PREFIX = "APPIDSAMPL"
TEAM = "TEAMSAMPLE"


def profile_blob(*, identity: str, **changes) -> bytes:
    entitlements = {
        "application-identifier": f"{PREFIX}.{identity}",
        "com.apple.developer.team-identifier": TEAM,
        "get-task-allow": False,
        "beta-reports-active": True,
        **changes.pop("entitlements", {}),
    }
    payload = {
        "ApplicationIdentifierPrefix": [PREFIX],
        "TeamIdentifier": [TEAM],
        "ExpirationDate": datetime(2999, 1, 1),
        "Platform": ["iOS"],
        "Entitlements": entitlements,
        **changes,
    }
    return b"cms-prefix" + plistlib.dumps(payload, fmt=plistlib.FMT_XML) + b"cms-suffix"


class RunWidgetRulesTest(unittest.TestCase):
    def setUp(self):
        self.saved = os.environ.pop(ENV_PROFILE, None)

    def tearDown(self):
        os.environ.pop(ENV_PROFILE, None)
        if self.saved is not None:
            os.environ[ENV_PROFILE] = self.saved

    def test_absent_profile_leaves_packaging_unconfigured(self):
        self.assertIsNone(profile_path_from_env())

    def test_relative_or_missing_profile_fails_closed(self):
        os.environ[ENV_PROFILE] = "relative.mobileprovision"
        with self.assertRaises(SystemExit):
            profile_path_from_env()
        os.environ[ENV_PROFILE] = "/tmp/drover-missing-runwidget.mobileprovision"
        with self.assertRaises(SystemExit):
            profile_path_from_env()

    def test_matching_widget_profile_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "widget.mobileprovision"
            path.write_bytes(profile_blob(identity=widget_identity(HOST)))
            profile = validate_widget_profile(path, host=HOST, distribution=True)
        self.assertEqual(
            profile["Entitlements"]["application-identifier"],
            f"{PREFIX}.{HOST}.RunWidget",
        )

    def test_host_profile_cannot_sign_the_widget(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.mobileprovision"
            path.write_bytes(profile_blob(identity=HOST))
            with self.assertRaises(SystemExit):
                validate_widget_profile(path, host=HOST, distribution=True)

    def test_distribution_refuses_development_and_expired_profiles(self):
        cases = [
            profile_blob(identity=widget_identity(HOST), entitlements={"get-task-allow": True}),
            profile_blob(identity=widget_identity(HOST), ExpirationDate=datetime(2020, 1, 1)),
            profile_blob(identity=widget_identity(DEV)),
            profile_blob(identity=widget_identity(HOST), Platform=["tvOS"]),
            b"not-a-profile",
        ]
        for blob in cases:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "widget.mobileprovision"
                path.write_bytes(blob)
                with self.assertRaises(SystemExit):
                    validate_widget_profile(path, host=HOST, distribution=True)

    def test_default_payload_omits_the_widget(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "DroverHand.app"
            app.mkdir()
            info = {"CFBundleIdentifier": HOST, "CFBundleSupportedPlatforms": ["iPhoneOS"]}
            self.assertFalse(inspect_widget(app, info, host=HOST, required=False))
            with self.assertRaises(SystemExit):
                inspect_widget(app, info, host=HOST, required=True)

    def test_packaged_widget_must_match_the_host(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "DroverHand.app"
            widget = app / "PlugIns" / "RunWidget.appex"
            widget.mkdir(parents=True)
            (widget / "RunWidget").write_bytes(b"widget")
            info = {
                "CFBundleIdentifier": HOST,
                "CFBundleVersion": "7",
                "CFBundleShortVersionString": "0.1.0",
                "CFBundleSupportedPlatforms": ["iPhoneOS"],
                "NSSupportsLiveActivities": True,
            }
            extension = {
                "CFBundleIdentifier": widget_identity(HOST),
                "CFBundleVersion": "7",
                "CFBundleShortVersionString": "0.1.0",
                "CFBundleSupportedPlatforms": ["iPhoneOS"],
                "NSExtension": {"NSExtensionPointIdentifier": "com.apple.widgetkit-extension"},
            }
            (app / "Info.plist").write_bytes(plistlib.dumps(info))
            (widget / "Info.plist").write_bytes(plistlib.dumps(extension))
            self.assertTrue(inspect_widget(app, info, host=HOST, required=True))
            extension["CFBundleIdentifier"] = HOST
            (widget / "Info.plist").write_bytes(plistlib.dumps(extension))
            with self.assertRaises(SystemExit):
                inspect_widget(app, info, host=HOST, required=True)

    def test_scripts_keep_the_widget_opt_in(self):
        package = (APPLE / "tools" / "package-testflight.sh").read_text()
        build = (APPLE / "tools" / "build.sh").read_text()
        catalyst = (APPLE / "tools" / "package-catalyst.sh").read_text()
        sign = (APPLE / "tools" / "sign-testflight.sh").read_text()
        self.assertIn(ENV_PROFILE, package)
        self.assertIn("ai.droverhand.client.dev", build)
        self.assertIn("iossimulator-arm64", build)
        self.assertIn("Mac Catalyst does not package RunWidget", catalyst)
        self.assertIn("DROVER_APPLE_RUN_WIDGET_PROFILE", sign)
        self.assertNotIn("codesign --force", package)


if __name__ == "__main__":
    unittest.main()
