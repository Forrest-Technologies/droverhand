#!/usr/bin/env python3
"""Hold the Apple notice packages and slice checks offline, with sample inputs."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_release
import catalyst_release
from apple_release import sha256_bytes

PACKAGES = [{"name": "@sample/package", "version": "1.0.0", "license": "MIT", "licenseText": "Sample license text."}]
CATALYST = catalyst_release.CATALYST_SLICE


class NoticePackageTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sdk = self.root / "sdk"
        (self.sdk / "hermes").mkdir(parents=True)
        (self.sdk / "hermes" / "LICENSE").write_bytes((apple_release.NOTICES / "texts/mit-hermes.txt").read_bytes())

    def rendered(self):
        return {
            "ios": apple_release.render_notices(version="0.1.0", build="1", js_packages=PACKAGES, sdk=self.sdk),
            "catalyst": catalyst_release.render_catalyst_notices(version="0.1.0", js_packages=PACKAGES, sdk=self.sdk),
        }

    def verify(self, text):
        path = self.root / apple_release.NOTICE_ASSET
        path.write_text(text, encoding="utf-8")
        apple_release.verify_packaged_notices(path)

    def test_both_packages_carry_every_notice_and_open_review(self):
        for platform, text in self.rendered().items():
            with self.subTest(platform):
                self.verify(text)
                self.assertIn("For SocketRocket software", text)
                self.assertIn('"Software" means the SocketRocket software', text)
                self.assertIn("Copyright 2012 Square Inc.", text)
                self.assertIn("socketrocket-patents-v2 (approval)", text)
                self.assertIn("@sample/package 1.0.0 (MIT)", text)
                self.assertIn("grants no license approval", text)

    def test_each_platform_names_its_own_identity_and_slices(self):
        text = self.rendered()
        self.assertIn("Application: ai.droverhand.client\nVersion: 0.1.0 (1)\n", text["ios"])
        self.assertNotIn(CATALYST, text["ios"])
        self.assertIn(f"Application: {catalyst_release.MAC_IDENTITY}\n", text["catalyst"])
        self.assertNotIn("built without Boost.Context", text["catalyst"])

    def test_losing_any_single_notice_fails(self):
        text = self.rendered()["ios"]
        for name in ("socketrocket-0.7.1-LICENSE.txt", "socketrocket-0.7.1-PATENTS.txt",
                     "socketrocket-0.7.1-HEADER.txt", "dtoa-NOTICE.txt", "boost-BSL-1.0.txt"):
            with self.subTest(name), self.assertRaises(SystemExit) as raised:
                body = (apple_release.NOTICES / "texts" / name).read_text(encoding="utf-8").rstrip()
                self.verify(text.replace(body, ""))
            self.assertIn(name, str(raised.exception))

    def test_an_edited_review_list_fails(self):
        with self.assertRaises(SystemExit) as raised:
            self.verify(self.rendered()["ios"].replace("socketrocket-patents-v2", "cleared"))
        self.assertIn("pending reviews", str(raised.exception))

    def test_a_missing_or_changed_hermes_license_fails(self):
        (self.sdk / "hermes" / "LICENSE").write_text("other terms")
        with self.assertRaises(SystemExit):
            self.rendered()
        (self.sdk / "hermes" / "LICENSE").unlink()
        with self.assertRaises(SystemExit):
            self.rendered()

    def test_clearing_the_review_file_does_not_open_distribution(self):
        notices = self.root / "notices"
        notices.mkdir()
        (notices / "components.json").write_bytes((apple_release.NOTICES / "components.json").read_bytes())
        (notices / "pending-reviews.json").write_text(
            json.dumps({"grantsApproval": False, "applicationId": "ai.droverhand.client", "items": []})
        )
        with patch.object(apple_release, "NOTICES", notices), self.assertRaises(SystemExit) as raised:
            apple_release.pending_reviews()
        self.assertIn("socketrocket-patents-v2", str(raised.exception))


class FrameworkSliceTest(unittest.TestCase):
    def test_only_the_recorded_slices_pass(self):
        names = ("React", "ReactNativeDependencies", "hermesvm")
        pins = {"shippedSlices": {"sample": {name: sha256_bytes(name.encode()) for name in names}}}
        with tempfile.TemporaryDirectory() as directory, patch.object(apple_release, "read_json", return_value=pins):
            frameworks = Path(directory)
            for name in names:
                (frameworks / f"{name}.framework").mkdir()
                (frameworks / f"{name}.framework" / name).write_bytes(name.encode())
            apple_release.verify_framework_slices(frameworks, "sample")

            extra = frameworks / "Extra.framework"
            extra.mkdir()
            with self.assertRaises(SystemExit):
                apple_release.verify_framework_slices(frameworks, "sample")
            extra.rmdir()

            (frameworks / "hermesvm.framework" / "hermesvm").write_bytes(b"changed")
            with self.assertRaises(SystemExit):
                apple_release.verify_framework_slices(frameworks, "sample")

    def test_ios_and_catalyst_slices_are_recorded_apart(self):
        pins = json.loads((apple_release.APPLE_ROOT / "audit/pins.json").read_text())
        slices = pins["shippedSlices"]
        self.assertEqual(set(slices), {"ios-arm64", CATALYST})
        for name in ("React", "ReactNativeDependencies", "hermesvm"):
            self.assertNotEqual(slices["ios-arm64"][name], slices[CATALYST][name])
        self.assertEqual(slices["ios-arm64"]["hermesvm"], pins["hermes"]["localIosArm64"]["sha256"])
        self.assertEqual(slices[CATALYST]["hermesvm"], pins["hermes"]["stockCatalyst"]["sha256"])
        self.assertEqual(slices["ios-arm64"]["ReactNativeDependencies"], pins["socketRocket"]["iosArm64DependenciesSha256"])


if __name__ == "__main__":
    unittest.main()
