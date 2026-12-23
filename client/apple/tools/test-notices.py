#!/usr/bin/env python3
"""Hold the Apple notice packages and slice checks offline, with sample inputs."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_release
import catalyst_release
import desktop_notices
import preview_approvals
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
        self.package = self.root / catalyst_release.DESKTOP / "packages/sample-1.0.0.dist-info"
        (self.package / "licenses").mkdir(parents=True)
        (self.package / "licenses/LICENSE").write_text("Sample package text")
        self.write_package("MIT")

    def write_package(self, terms):
        lines = ("Name: sample", "Version: 1.0.0", f"License-Expression: {terms}", "License-File: LICENSE")
        (self.package / "METADATA").write_text("\n".join(lines) + "\n")

    def test_the_mac_package_carries_the_notices_of_the_desktop_helper(self):
        texts = self.rendered()
        for name in ("CPython 3.13", "OpenSSL 3.5", "Sample package text"):
            self.assertIn(name, texts["mac"])
            self.assertNotIn(name, texts["ios"])
        self.write_package("MIT AND LGPL-2.1-or-later")
        with self.assertRaisesRegex(SystemExit, "outside licenses/allowed.json: LGPL"):
            self.rendered()

    def rendered(self):
        return {
            "ios": apple_release.render_notices(version="0.1.0", build="1", js_packages=PACKAGES, sdk=self.sdk),
            "mac": catalyst_release.render_catalyst_notices(
                version="0.1.0", js_packages=PACKAGES, sdk=self.sdk, app=self.root
            ),
        }

    def verify(self, text, platform="ios"):
        path = self.root / apple_release.NOTICE_ASSET
        path.write_text(text, encoding="utf-8")
        apple_release.verify_packaged_notices(path, platform)

    def test_both_packages_carry_every_notice_and_scoped_review(self):
        for platform, text in self.rendered().items():
            with self.subTest(platform):
                self.verify(text, platform)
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
        self.assertIn(f"Application: {catalyst_release.MAC_IDENTITY}\n", text["mac"])
        self.assertIn("stock hermesvm.xcframework ios-arm64 with Boost.Context", text["ios"])
        self.assertNotIn("with Boost.Context", text["mac"])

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
        self.assertIn("maintainer reviews", str(raised.exception))

    def test_a_package_names_its_own_channel_and_cannot_pass_as_the_other_platform(self):
        text = self.rendered()
        self.assertIn("Channel: TestFlight, internal testers only\n", text["ios"])
        self.assertIn("Channel: Notarized disk image in a public GitHub prerelease\n", text["mac"])
        for rendered in text.values():
            self.assertEqual(rendered.count("Status: approved for this preview."), 4)
            self.assertNotIn("Status: open.", rendered)
            self.assertNotIn("unsigned", rendered.split("1. Native frameworks")[0])
        with self.assertRaises(SystemExit):
            self.verify(text["ios"], "mac")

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


class PreviewApprovalTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.notices = self.root / "notices"
        shutil.copytree(apple_release.NOTICES, self.notices)

    def test_the_scopes_match_the_packages(self):
        self.assertEqual(preview_approvals.PLATFORMS["ios"]["application"], apple_release.RELEASE_IDENTITY)
        self.assertEqual(preview_approvals.PLATFORMS["mac"]["application"], catalyst_release.MAC_IDENTITY)
        self.assertEqual(preview_approvals.PLATFORMS["mac"]["slice"], CATALYST)
        for platform in ("ios", "mac"):
            self.assertEqual(preview_approvals.missing(platform, self.notices), [])

    def test_missing_policy_closes_both_channels(self):
        (self.notices / "preview-approvals.json").unlink()
        for platform in ("ios", "mac"):
            self.assertTrue(preview_approvals.missing(platform, self.notices))

    def test_either_identity_or_channel_change_invalidates_the_scope(self):
        for key in ("application", "channel"):
            changed = {**preview_approvals.PLATFORMS["ios"], key: "other"}
            with self.subTest(key), patch.dict(preview_approvals.PLATFORMS, ios=changed):
                self.assertTrue(preview_approvals.missing("ios", self.notices))

    def test_a_changed_desktop_runtime_needs_a_review_of_the_mac_channel_only(self):
        changed = {**desktop_notices.scope(), "runtime": "other"}
        with patch.object(desktop_notices, "scope", return_value=changed):
            self.assertEqual(preview_approvals.missing("ios", self.notices), [])
            self.assertTrue(preview_approvals.missing("mac", self.notices))

    def test_changed_terms_inventory_or_notice_hash_requires_review(self):
        for name in ("components.json", "pending-reviews.json", "texts.sha256"):
            with self.subTest(name):
                path = self.notices / name
                original = path.read_text()
                if name.endswith(".json"):
                    data = json.loads(original)
                    data["components" if name == "components.json" else "items"][0]["name"] = "changed"
                    path.write_text(json.dumps(data))
                else:
                    path.write_text("changed")
                for platform in ("ios", "mac"):
                    self.assertTrue(preview_approvals.missing(platform, self.notices))
                path.write_text(original)

    def test_the_supporting_document_must_carry_the_notices(self):
        with patch.object(preview_approvals, "REPO_ROOT", self.root):
            self.assertTrue(preview_approvals.missing("ios", self.notices))
            doc = self.root / "client/apple/README.md"
            doc.parent.mkdir(parents=True)
            doc.write_text("No notices")
            missing = preview_approvals.missing("mac", self.notices)
            for name in ("dtoa-NOTICE.txt", "gfmt-NOTICE.txt"):
                self.assertIn(name, missing[0])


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
        self.assertEqual(slices["ios-arm64"]["hermesvm"], pins["hermes"]["stockIosArm64"]["sha256"])
        self.assertEqual(slices[CATALYST]["hermesvm"], pins["hermes"]["stockCatalyst"]["sha256"])
        self.assertEqual(slices["ios-arm64"]["ReactNativeDependencies"], pins["socketRocket"]["iosArm64DependenciesSha256"])


if __name__ == "__main__":
    unittest.main()
