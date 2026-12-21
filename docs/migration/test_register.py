#!/usr/bin/env python3
"""Offline tests for register.py. Run: python3 -B docs/migration/test_register.py"""

import copy
import unittest
from pathlib import Path

import register

INVENTORY = register.resolve_states(register.load())
ISSUES = register.load_issues()


def capability(inventory, name):
    return next(item for item in inventory["capabilities"] if item["id"] == name)


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.inventory = copy.deepcopy(INVENTORY)
        self.issues = copy.deepcopy(ISSUES)

    def problems(self):
        return register.check_rules(self.inventory, self.issues)

    def assertReports(self, words, errors):
        self.assertTrue(any(words in error for error in errors), f"{words!r} not in {errors}")

    def test_the_committed_register_is_consistent(self):
        self.assertEqual(register.check(), [])

    def test_sample_evidence_after_wave_four_is_not_server_only(self):
        for name in ("bots.picture-generation", "bots.import-export", "bots.notify"):
            item = capability(self.inventory, name)
            label = register.tested(item, "missing", self.inventory)
            self.assertEqual(label, register.TESTED[item["tested"]])

    def test_a_gap_needs_a_package_and_an_explanation(self):
        del capability(self.inventory, "chat.agent-cards")["gap"]
        self.assertReports("chat.agent-cards: a missing capability needs a gap", self.problems())

    def test_retired_needs_a_settled_decision(self):
        item = capability(self.inventory, "connector.browser-extension")
        item["states"]["develop"] = "retired"
        self.assertReports("connector.browser-extension: retired needs a settled decision", self.problems())

    def test_a_test_level_needs_evidence_at_that_level(self):
        capability(self.inventory, "push.expo")["tested"] = "device"
        self.assertReports("push.expo: test level device has no evidence", self.problems())

    def test_a_closed_issue_cannot_track_work(self):
        self.issues["issues"]["1861"]["state"] = "CLOSED"
        self.assertReports("#1861 is closed", self.problems())

    def test_packages_and_issue_links_cannot_name_an_owner(self):
        self.inventory["packages"]["git"]["owner"] = "someone"
        capability(self.inventory, "connector.cli")["issues"][0]["assignee"] = "someone"
        errors = self.problems()
        self.assertReports("package git: unexpected or missing field", errors)
        self.assertReports("connector.cli: an issue link has a number and a role only", errors)

    def test_package_dependencies_cannot_form_a_cycle(self):
        self.inventory["packages"]["models-admin"]["dependsOn"] = ["first-run"]
        self.assertReports("Work packages depend on each other", self.problems())

    def test_missing_source_files_are_reported(self):
        capability(self.inventory, "chat.drafts")["sources"].append("client/src/Nowhere.tsx")
        self.assertReports("client/src/Nowhere.tsx does not exist", self.problems())

    def test_coverage_reports_missing_unknown_and_repeated_names(self):
        item = capability(self.inventory, "chat.export")
        item["operations"] = ["Invented", "GetThread"]
        errors = register.check_coverage(self.inventory)
        self.assertReports("ExportConversation is not mapped", errors)
        self.assertReports("Invented does not exist", errors)
        self.assertReports("GetThread is mapped more than once", errors)

    def test_bot_states_follow_the_existing_audit(self):
        self.assertEqual(register.combined_state(["editable", "editable"]), "implemented")
        self.assertEqual(register.combined_state(["editable", "missing"]), "partial")
        self.assertEqual(register.combined_state(["pilot_only"]), "partial")
        self.assertEqual(register.combined_state(["partial"]), "partial")
        self.assertEqual(register.combined_state(["preserved"]), "preserved")
        self.assertEqual(register.combined_state(["missing", "missing"]), "missing")

    def test_explicit_develop_bot_states_must_match_the_current_audit(self):
        raw = register.load()
        self.assertFalse(
            any(item["states"]["develop"] == "from_audit" for item in raw["capabilities"]),
            "develop bot rows are explicit; validation must not depend on from_audit",
        )
        self.assertEqual(register.check_develop_audit(self.inventory), [])
        capability(self.inventory, "bots.identity")["states"]["develop"] = "missing"
        capability(self.inventory, "space.rules")["states"]["develop"] = "missing"
        capability(self.inventory, "sandbox.console")["states"]["develop"] = "implemented"
        errors = register.check_develop_audit(self.inventory)
        self.assertReports("bots.identity says missing on develop", errors)
        self.assertReports("space.rules says missing on develop", errors)
        self.assertReports("sandbox.console says implemented on develop", errors)

    def test_offline_check_rejects_a_wrong_explicit_develop_bot_state(self):
        raw = register.load()
        capability(raw, "space.rules")["states"]["develop"] = "missing"
        load = register.load
        register.load = lambda: raw
        try:
            errors = register.check()
        finally:
            register.load = load
        self.assertReports("space.rules says missing on develop", errors)

    def test_history_checks_explicit_develop_bot_states_and_keeps_wave4(self):
        self.assertEqual(register.check_history(self.inventory), [])
        capability(self.inventory, "space.bot-defaults")["states"]["develop"] = "partial"
        capability(self.inventory, "bots.identity")["states"]["wave4"] = "missing"
        errors = register.check_history(self.inventory)
        self.assertReports("history: space.bot-defaults says partial on develop", errors)
        self.assertReports("history: bots.identity says missing on wave4", errors)
        retired = capability(self.inventory, "bots.sprite-animation")
        self.assertEqual(retired["states"]["develop"], "retired")
        self.assertEqual(retired["states"]["wave4"], "retired")

    def test_a_platform_can_differ_from_the_shared_feature(self):
        states = {p: {i["id"]: s for i, s, _ in register.platform_rows(self.inventory, p)} for p in ("web", "ios")}
        self.assertEqual(states["web"]["calls.live-audio"], "partial")
        self.assertEqual(states["ios"]["calls.live-audio"], "implemented")
        self.assertNotIn("push.web", states["ios"])

    def test_broken_links_and_anchors_are_reported(self):
        page = register.HERE / "sample.md"
        text = "# Sample page\n[a](#sample-page) [b](#nowhere) [c](gone.md) [d](README.md#words)\n"
        errors = register.check_links({page: text})
        self.assertEqual(len(errors), 2, errors)
        self.assertReports("#nowhere", errors)
        self.assertReports("gone.md", errors)

    def test_every_capability_appears_in_the_matrix_and_a_platform(self):
        pages = register.render(self.inventory, self.issues)
        platform_text = "".join(text for path, text in pages.items() if path.parent.name == "platforms")
        for item in self.inventory["capabilities"]:
            anchor = "capabilities.md#" + register.slug(item["id"]) + ")"
            self.assertIn(anchor, pages[register.HERE / "matrix.md"])
            self.assertIn(anchor, platform_text)

    def test_pages_do_not_depend_on_the_working_directory(self):
        self.assertEqual(register.ROOT, Path(register.__file__).resolve().parents[2])

    def test_develop_is_the_current_baseline_and_wave4_stays_historical(self):
        pages = register.render(self.inventory, self.issues)
        matrix = pages[register.HERE / "matrix.md"]
        coverage = pages[register.HERE / "coverage.md"]
        self.assertIn("| Capability | .NET | Wave 4 | develop |", matrix)
        self.assertNotIn("| Capability | .NET | develop | Wave 4 |", matrix)
        self.assertIn("## What develop changes since Wave 4", coverage)
        self.assertNotIn("## What Wave 4 changes", coverage)
        self.assertEqual(self.inventory["refs"]["develop"]["commit"], "e499b2c28b1110475577b2908647d827064ed532")
        self.assertEqual(self.inventory["refs"]["dotnet"]["name"], "dotnet-final")
        self.assertEqual(self.inventory["refs"]["wave4"]["commit"], "d64fb3dda88ed273c07876124fa5a15a98243a54")


if __name__ == "__main__":
    unittest.main()
