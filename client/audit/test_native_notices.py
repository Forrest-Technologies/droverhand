#!/usr/bin/env python3
"""Hold the native license inventory rules offline, against the merged policy."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import native_notices

CLIENT = Path(__file__).resolve().parents[1]
PERMITTED = {"MIT", "BSL-1.0", "dtoa"}
REVIEW = {"id": "patents", "kind": "approval", "component": "sample 1.0", "reason": "Sample reason."}


def component(**changes) -> dict:
    return {"ref": "sample", "terms": ["MIT"], "texts": ["texts/sample.txt"], **changes}


class InventoryRulesTest(unittest.TestCase):
    def problems(self, components, reviews=()):
        return " ".join(native_notices.inventory_problems(list(components), list(reviews), PERMITTED))

    def test_permitted_terms_need_no_review(self):
        self.assertEqual(self.problems([component(terms=["MIT", "BSL-1.0"])]), "")

    def test_other_terms_are_held_by_an_open_review(self):
        held = component(terms=["MPL-2.0"], reviews=["patents"])
        self.assertEqual(self.problems([held], [REVIEW]), "")
        self.assertIn("without an open review", self.problems([component(terms=["MPL-2.0"])]))

    def test_deleting_a_review_does_not_clear_its_component(self):
        held = component(terms=["MPL-2.0"], reviews=["patents"])
        self.assertIn("no longer lists", self.problems([held]))

    def test_an_obligation_cannot_hold_unapproved_terms(self):
        obligation = {**REVIEW, "kind": "obligation"}
        held = component(terms=["MPL-2.0"], reviews=["patents"])
        self.assertIn("without an open review", self.problems([held], [obligation]))
        self.assertEqual(self.problems([component(reviews=["patents"])], [obligation]), "")

    def test_a_license_review_of_permitted_terms_is_stale(self):
        self.assertIn("policy permits", self.problems([component(reviews=["patents"])], [REVIEW]))

    def test_unknown_duplicate_and_orphaned_entries_are_reported(self):
        held = component(terms=["MPL-2.0"], reviews=["patents"])
        self.assertIn("names no component", self.problems([component()], [REVIEW]))
        self.assertIn("listed twice", self.problems([held], [REVIEW, REVIEW]))
        self.assertIn("listed twice", self.problems([component(), component()]))
        self.assertIn("needs a kind", self.problems([held], [{**REVIEW, "kind": "waived"}]))

    def test_terms_texts_and_selections_are_complete(self):
        self.assertIn("must name its terms", self.problems([component(texts=[])]))
        self.assertIn("must name its terms", self.problems([component(terms=[])]))
        self.assertIn("does not offer", self.problems([component(offered=["BSL-1.0", "dtoa"])]))

    def test_texts_may_be_missing_only_while_an_approval_is_open(self):
        held = component(terms=["LicenseRef-SDK"], texts=[], reviews=["patents"])
        self.assertEqual(self.problems([held], [REVIEW]), "")
        self.assertIn("notice texts", self.problems([held], [{**REVIEW, "kind": "terms"}]))
        self.assertIn("notice texts", self.problems([held]))

    def test_only_the_allowlist_permits_terms(self):
        allowed = json.loads((CLIENT.parent / "licenses/allowed.json").read_text())
        self.assertEqual(native_notices.permitted_terms(), set(allowed))

    def test_an_inventory_cannot_grant_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "components.json"
            path.write_text(json.dumps({"grantsApproval": True, "components": []}))
            with self.assertRaises(SystemExit):
                native_notices.load_inventory(path)

    def test_packaged_text_must_match_word_for_word(self):
        native_notices.require_packaged("before\nfull text\nafter", {"sample": "full text"}, "app")
        for notices, text in (("full", "full text"), ("full text", "")):
            with self.assertRaises(SystemExit) as raised:
                native_notices.require_packaged(notices, {"sample": text}, "app")
            self.assertIn("sample", str(raised.exception))

    def test_npm_names_keep_their_scope(self):
        self.assertEqual(native_notices.npm_name("node_modules/@babel/runtime", {}), "@babel/runtime")
        nested = "node_modules/react-native/node_modules/@react-native/normalize-colors"
        self.assertEqual(native_notices.npm_name(nested, {}), "@react-native/normalize-colors")
        self.assertEqual(native_notices.npm_name("node_modules/alias", {"name": "real"}), "real")


class RecordedInventoryTest(unittest.TestCase):
    # These stay closed until a maintainer records a decision. Clearing one is a
    # reviewed change to this list, the inventory and the policy record together.
    OPEN = {
        "android": {
            "bolts-patents-v2": "approval",
            "okhttp-public-suffix-mpl": "approval",
            "hermes-llvh-embedded-texts": "terms",
            "apache-llvm-exception": "terms",
            "firebase-play-services-sdk-license": "approval",
            "native-supporting-documentation": "obligation",
        },
        "apple": {
            "socketrocket-patents-v2": "approval",
            "hermes-llvh-embedded-texts": "terms",
            "apache-llvm-exception": "terms",
            "native-supporting-documentation": "obligation",
        },
    }

    def load(self, platform):
        notices = CLIENT / platform / "notices"
        pending = json.loads((notices / "pending-reviews.json").read_text())
        return native_notices.load_inventory(notices / "components.json"), pending

    def test_both_platforms_match_the_policy(self):
        for platform in self.OPEN:
            with self.subTest(platform):
                components, pending = self.load(platform)
                self.assertIs(pending["grantsApproval"], False)
                native_notices.require_inventory(components, pending["items"])

    def test_the_open_reviews_are_exactly_the_unresolved_ones(self):
        for platform, expected in self.OPEN.items():
            with self.subTest(platform):
                _, pending = self.load(platform)
                self.assertEqual({item["id"]: item["kind"] for item in pending["items"]}, expected)

    def test_dropping_any_review_fails_closed(self):
        for platform in self.OPEN:
            components, pending = self.load(platform)
            for item in pending["items"]:
                with self.subTest(platform, review=item["id"]), self.assertRaises(SystemExit):
                    native_notices.require_inventory(components, [other for other in pending["items"] if other is not item])

    def test_relabelling_unapproved_terms_is_the_only_other_way_out_and_is_pinned(self):
        unresolved = {
            "android": {"MPL-2.0", "LicenseRef-Facebook-PATENTS-v2", "LicenseRef-Unicode-ConvertUTF-2001-2004",
                        "LicenseRef-Henry-Spencer-regex", "LicenseRef-Solar-Designer-MD5",
                        "Apache-2.0 WITH LLVM-exception", "LicenseRef-Android-SDK-License"},
            "apple": {"LicenseRef-SocketRocket-LICENSE", "LicenseRef-Facebook-PATENTS-v2",
                      "LicenseRef-Unicode-ConvertUTF-2001-2004", "LicenseRef-Henry-Spencer-regex",
                      "LicenseRef-Solar-Designer-MD5", "Apache-2.0 WITH LLVM-exception"},
        }
        permitted = native_notices.permitted_terms()
        for platform, expected in unresolved.items():
            with self.subTest(platform):
                components, _ = self.load(platform)
                self.assertEqual({term for item in components for term in item["terms"]} - permitted, expected)

    def test_every_named_text_is_vendored(self):
        for platform in self.OPEN:
            components, _ = self.load(platform)
            for item in components:
                for text in item["texts"]:
                    with self.subTest(platform, text=text):
                        self.assertTrue((CLIENT / platform / "notices" / text).is_file())

    def test_the_firebase_review_covers_the_pinned_dependency(self):
        components, _ = self.load("android")
        firebase = next(item for item in components if item["ref"] == "firebase-play-services")
        pinned = (CLIENT / "android/gradle/libs.versions.toml").read_text()
        self.assertIn(f'firebaseMessaging = "{firebase["version"].removeprefix("firebase-messaging-")}"', pinned)
        record = (CLIENT.parent / "docs/architecture/android-license-decisions.md").read_text()
        listed = re.findall(r"^\| `(com\.google\.[\w.]+:[\w-]+)` \| ([\d.]+) \|$", record, re.MULTILINE)
        self.assertEqual([f"{name}:{version}" for name, version in listed], firebase["artifacts"])

    def test_the_documentation_carries_the_notices_that_ask_for_it(self):
        for platform in self.OPEN:
            readme = (CLIENT / platform / "README.md").read_text()
            for name in ("dtoa-NOTICE.txt", "gfmt-NOTICE.txt"):
                with self.subTest(platform, notice=name):
                    self.assertIn(native_notices.notice_text(CLIENT / platform / "notices/texts" / name), readme)
        self.assertIn("based in part on the work of the Independent JPEG Group", (CLIENT / "android/README.md").read_text())


if __name__ == "__main__":
    unittest.main()
