"""Offline fixtures for release discovery and the restored graph check."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
import unittest


check = runpy.run_path(str(Path(__file__).with_name("check-ai-releases.py")))
AI = "Microsoft.Extensions.AI"
AGENT = "Microsoft.Agents.AI"
REVIEW = f"### [{AI} 11.1.0](https://github.com/dotnet/extensions/releases/tag/v11.1.0)"


class PlanCatalog(unittest.TestCase):
    def test_only_listed_models_raise_the_minimum_client_version(self):
        verify = runpy.run_path(str(Path(__file__).with_name("check-plan-catalog.py")))["check"]
        models = [
            {"visibility": "list", "minimal_client_version": "0.9.0"},
            {"visibility": "list", "minimal_client_version": "0.10.0"},
            {"visibility": "hide", "minimal_client_version": "0.11.0"},
        ]
        verify("0.10.0", models)
        with self.assertRaisesRegex(SystemExit, "need 0.10.0"):
            verify("0.9.1", models)
        with self.assertRaisesRegex(SystemExit, "No listed models"):
            verify("0.10.0", [])


class Releases(unittest.TestCase):
    def test_each_new_version_is_reported_including_previews(self):
        versions = ["11.1.0", "11.2.0-preview.2", "11.2.0-preview.10"]
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit):
            check["report"]({AI: versions[0]}, lambda name: (versions[-1], versions))
        for version in versions[1:]:
            self.assertIn(f"dotnet/extensions/releases/tag/v{version}", output.getvalue())

    def test_current_release_is_accepted(self):
        check["report"]({AGENT: "1.29.0"}, lambda name: ("1.29.0", ["1.29.0"]))
        check["check_graph"]({AI: "11.1.0"}, [(AI, "11.1.0", "app")], REVIEW)

    def test_review_is_required_for_each_family_version(self):
        with self.assertRaises(SystemExit):
            check["check_graph"]({AI: "11.2.0"}, [(AI, "11.2.0", "app")], REVIEW)

    def test_unpinned_transitive_or_divergent_project_fails(self):
        for name, version in [(AI + ".Evaluation", "11.1.0"), (AI, "11.0.1")]:
            graph = [(AI, "11.1.0", "app"), (name, version, "other")]
            with self.assertRaises(SystemExit):
                check["check_graph"]({AI: "11.1.0"}, graph, REVIEW)

    def test_missing_restore_fails(self):
        with self.assertRaises(SystemExit):
            check["check_graph"]({AI: "11.1.0"}, [], REVIEW)


if __name__ == "__main__":
    unittest.main()
