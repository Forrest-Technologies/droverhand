#!/usr/bin/env python3
"""Hold the Apple notice packages and slice checks offline, with sample inputs."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_release
import catalyst_release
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

    def rendered(self):
        return {
            "ios": apple_release.render_notices(version="0.1.0", build="1", js_packages=PACKAGES, sdk=self.sdk),
            "mac": catalyst_release.render_catalyst_notices(version="0.1.0", js_packages=PACKAGES, sdk=self.sdk),
        }

    def verify(self, text, platform="ios"):
        path = self.root / apple_release.NOTICE_ASSET
        path.write_text(text, encoding="utf-8")
        apple_release.verify_packaged_notices(path, platform)

    def test_both_packages_carry_every_notice_and_open_review(self):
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
        self.assertNotIn("built without Boost.Context", text["mac"])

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
            self.assertEqual(rendered.count("Status: open."), 4)
            self.assertNotIn("Status: approved", rendered)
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
    """Complete records here are synthetic. The repository's own record approves nothing."""

    TODAY = date(2027, 1, 10)
    LINK = "https://github.com/Forrest-Technologies/droverhand/pull/1#pullrequestreview-"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.notices = Path(directory.name) / "notices"
        shutil.copytree(apple_release.NOTICES, self.notices)
        self.reviews = {item["id"]: item for item in apple_release.pending_reviews()["items"]}
        self.record = json.loads((self.notices / "preview-approvals.json").read_text())

    def digest(self, platform, name):
        return preview_approvals.scope_digest(preview_approvals.scope(platform, self.reviews[name], self.notices))

    def complete(self, platform, name):
        digest = self.digest(platform, name)
        entry = self.record["decisions"][platform][name]
        entry["approvals"] = [
            {"maintainer": login, "date": f"2027-01-0{index}", "link": f"{self.LINK}{index}", "scope": digest}
            for index, login in enumerate(preview_approvals.MAINTAINERS, 1)
        ]
        if "counsel" in entry:
            entry["counsel"] = {
                "date": "2027-01-03", "link": f"{self.LINK}3", "scope": digest,
                "exposure": "resolved", "distributingEntities": ["Sample entity"],
            }
            entry["replacement"] = {"owner": "sample", "reviewBy": "2027-03-01"}
        return entry

    def missing(self, platform, name, today=TODAY, record=None):
        (self.notices / "preview-approvals.json").write_text(json.dumps(record or self.record))
        return "; ".join(preview_approvals.status(platform, self.reviews[name], self.notices, today)[0])

    def test_the_recorded_report_opens_nothing(self):
        self.assertTrue(all(report["countsAsApproval"] is False for report in self.record["reports"]))
        self.assertEqual(set(self.record["decisions"]), set(preview_approvals.PLATFORMS))
        for platform, decisions in self.record["decisions"].items():
            self.assertEqual(set(decisions), set(self.reviews))
            self.assertEqual(set(apple_release.open_reviews(platform)), set(self.reviews))
            for name, entry in decisions.items():
                with self.subTest(platform, review=name):
                    self.assertEqual(entry["approvals"], [])
                    self.assertIsNone(entry.get("counsel"))
                    self.assertIsNone(entry.get("replacement"))
                    missing = self.missing(platform, name)
                    for maintainer in preview_approvals.MAINTAINERS:
                        self.assertIn(f"approval by {maintainer}", missing)

    def test_complete_evidence_opens_one_review_on_one_platform(self):
        for name in self.reviews:
            with self.subTest(name):
                self.complete("ios", name)
                self.assertEqual(self.missing("ios", name), "")
                self.assertIn("approval by", self.missing("mac", name))
        self.record["decisions"]["mac"] = self.record["decisions"]["ios"]
        for name in self.reviews:
            self.assertIn("approval by", self.missing("mac", name))

    def test_incomplete_approvals_stay_closed(self):
        name = "apache-llvm-exception"
        self.complete("ios", name)
        approvals = self.record["decisions"]["ios"][name]["approvals"]
        good = copy.deepcopy(approvals)
        for key, value in (
            ("maintainer", "someone-else"), ("maintainer", good[1]["maintainer"]), ("date", "2027-02-01"),
            ("date", "19 December"), ("date", None), ("link", good[1]["link"]), ("link", None),
            ("link", "https://github.com/Forrest-Technologies/droverhand/pull/1"),
            ("link", "https://example.invalid/pull/1#pullrequestreview-1"), ("scope", "0" * 64), ("scope", None),
        ):
            with self.subTest(key, value=value):
                approvals[:] = copy.deepcopy(good)
                approvals[0][key] = value
                self.assertNotEqual(self.missing("ios", name), "")
        approvals[:] = good[:1]
        self.assertIn(f"approval by {good[1]['maintainer']}", self.missing("ios", name))

    def test_pinned_notice_and_terms_reviews_survive_the_patent_renewal_date(self):
        for name in ("apache-llvm-exception", "native-supporting-documentation", "hermes-llvh-embedded-texts"):
            self.complete("ios", name)
            self.assertEqual(self.missing("ios", name, date(2027, 7, 2)), "")

    def test_patent_approvals_expire_six_months_after_the_second_one(self):
        name = "socketrocket-patents-v2"
        self.complete("ios", name)["replacement"]["reviewBy"] = "2027-08-01"
        self.assertEqual(self.missing("ios", name, date(2027, 7, 1)), "")
        self.assertIn("expired on 2027-07-02", self.missing("ios", name, date(2027, 7, 2)))
        self.assertEqual(preview_approvals.months_after(date(2027, 8, 31), 6), date(2028, 2, 29))

    def test_patent_terms_also_need_counsel_and_a_replacement_owner(self):
        name = "socketrocket-patents-v2"
        self.complete("ios", name)
        for part, key, value, message in (
            ("counsel", "exposure", "unresolved", "counsel"), ("counsel", "distributingEntities", [], "counsel"),
            ("counsel", "distributingEntities", [" "], "counsel"), ("counsel", "date", None, "counsel"),
            ("counsel", "link", "", "counsel"), ("counsel", "scope", "0" * 64, "counsel"),
            ("replacement", "owner", "", "replacement owner"),
            ("replacement", "reviewBy", "2027-01-09", "replacement owner"),
        ):
            with self.subTest(part, key=key, value=value):
                record = copy.deepcopy(self.record)
                record["decisions"]["ios"][name][part][key] = value
                self.assertIn(message, self.missing("ios", name, record=record))

    def test_the_named_documentation_must_carry_the_notices(self):
        name = "native-supporting-documentation"
        for relative, message in ((None, "supporting documentation"), ("client/README.md", "dtoa-NOTICE.txt")):
            with self.subTest(relative):
                self.record["decisions"]["ios"][name]["documentation"] = relative
                self.missing("ios", name)  # Write the record first: the scope covers the named document.
                self.complete("ios", name)
                self.assertIn(message, self.missing("ios", name))

    def test_any_change_to_the_scope_voids_the_approvals(self):
        name = "socketrocket-patents-v2"
        self.complete("ios", name)
        self.assertEqual(self.missing("ios", name), "")
        components = self.notices / "components.json"
        original = components.read_text()
        components.write_text(original.replace('"0.7.1"', '"0.7.2"'))
        self.assertIn("approval by", self.missing("ios", name))
        components.write_text(original)
        hashes = self.notices / "texts.sha256"
        hashes.write_text(hashes.read_text().replace("f610c8f0", "00000000"))
        self.assertIn("approval by", self.missing("ios", name))
        shutil.copy(apple_release.NOTICES / "texts.sha256", hashes)
        self.assertEqual(self.missing("ios", name), "")
        alternatives = {**preview_approvals.PLATFORMS["mac"], "application": "com.forresttechnologies.drover.client"}
        for key in ("application", "channel", "slice"):
            changed = {**preview_approvals.PLATFORMS["ios"], key: alternatives[key]}
            with self.subTest(key), patch.dict(preview_approvals.PLATFORMS, ios=changed):
                self.assertIn("approval by", self.missing("ios", name))

    def test_the_scopes_match_the_packages_and_the_decision_sheet(self):
        self.assertEqual(preview_approvals.PLATFORMS["ios"]["application"], apple_release.RELEASE_IDENTITY)
        self.assertEqual(preview_approvals.PLATFORMS["mac"]["application"], catalyst_release.MAC_IDENTITY)
        self.assertEqual(preview_approvals.PLATFORMS["mac"]["slice"], CATALYST)
        sheet = (apple_release.REPO_ROOT / "docs/architecture/mobile-preview-license-decisions.md").read_text()
        for platform in preview_approvals.PLATFORMS:
            for name in self.reviews:
                with self.subTest(platform, review=name):
                    self.assertIn(f"`{self.digest(platform, name)}`", sheet)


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
