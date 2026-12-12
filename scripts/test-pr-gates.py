"""Run the actual gate commands with synthetic job results and a throwaway Git history."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


def jobs(name):
    return yaml.safe_load(Path(f".github/workflows/{name}.yml").read_text())["jobs"]


ci = jobs("ci")
native = jobs("native")
security = jobs("security")


def passes(job, **env):
    command = job["steps"][-1]["run"]
    return subprocess.run(
        ["bash", "-ec", command], env={**os.environ, **env}, stdout=subprocess.DEVNULL
    ).returncode == 0


class Gates(unittest.TestCase):
    def test_required_check(self):
        gate = ci["build-test"]
        self.assertEqual(gate["name"], "Build, format, test")
        for event, scope, expected in (
            ("pull_request", "clients", "success"),
            ("pull_request", "docs", "skipped"),
            ("push", "push", "skipped"),
        ):
            results = {name: {"result": "success"} for name in gate["needs"]}
            results["native-plan"]["outputs"] = {"scope": scope}
            results["native"]["result"] = expected

            def accepted():
                return passes(gate, GITHUB_EVENT_NAME=event, RESULTS=json.dumps(results))

            self.assertTrue(accepted())
            for name, job in results.items():
                original = job["result"]
                for status in ("cancelled", "failure", "skipped", "success"):
                    job["result"] = status
                    self.assertEqual(accepted(), original == status, (scope, name, status))
                job["result"] = original
            results["native-plan"]["outputs"] = {}
            self.assertFalse(accepted())

    def test_forks_only_skip_ios(self):
        gate = native["verify"]
        for fork in ("true", "false"):
            env = dict(FORK=fork, IOS="skipped" if fork == "true" else "success",
                       DESKTOP="success", ANDROID="success", BROWSER="success")
            self.assertTrue(passes(gate, **env))
            for platform in ("IOS", "DESKTOP", "ANDROID", "BROWSER"):
                for result in ("cancelled", "failure", "skipped", "success"):
                    self.assertEqual(passes(gate, **{**env, platform: result}), result == env[platform])

    def test_codeql_keeps_the_base_configuration(self):
        analysis = security["codeql"]
        self.assertEqual(analysis["name"], "Static analysis (CodeQL)")
        init = next(step for step in analysis["steps"] if "codeql-action/init@" in step["uses"])
        self.assertEqual(init["with"]["languages"], "csharp, actions, javascript-typescript, python")
        self.assertEqual(init["with"]["queries"], "security-extended")

    def test_mobile_variants(self):
        for group in (native["android"], native["ios"]):
            for result in ("success", "failure", "cancelled", "skipped"):
                self.assertEqual(passes(group, RESULT=result), result == "success")

    def test_scope(self):
        with tempfile.TemporaryDirectory() as root:
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            Path(root, "source.cs").write_text("source")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            output = Path(root, "output")

            def plan(parent):
                output.write_text("")
                return subprocess.run(
                    ["bash", "-ec", ci["native-plan"]["steps"][-1]["run"]], cwd=root,
                    env={**os.environ, "BASE": parent, "GITHUB_OUTPUT": str(output),
                         "GITHUB_EVENT_NAME": "pull_request"},
                ).returncode

            Path(root, "docs").mkdir()
            Path(root, "docs", "diagram.png").touch()
            Path(root, "README.md").touch()
            git("add", ".")
            git("commit", "-qm", "docs")
            self.assertEqual(plan(base), 0)
            self.assertEqual(output.read_text().strip(), "scope=docs")
            self.assertNotEqual(plan("wrong"), 0)
            base = git("rev-parse", "HEAD")
            git("mv", "source.cs", "docs/source.md")
            git("commit", "-qm", "move code to docs")
            self.assertEqual(plan(base), 0)
            self.assertEqual(output.read_text().strip(), "scope=clients")


if __name__ == "__main__":
    unittest.main()
