"""Run the actual gate commands with synthetic job results and a throwaway Git history."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

import native_coverage as coverage


def jobs(name):
    return yaml.safe_load(Path(f".github/workflows/{name}.yml").read_text())["jobs"]


ci = jobs("ci")
native = jobs("native")
security = jobs("security")


def passes(job, **env):
    command = job["steps"][-1]["run"]
    return subprocess.run(
        ["bash", "-ec", command], env={**os.environ, **env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode == 0


class Gates(unittest.TestCase):
    def test_required_check(self):
        gate = ci["build-test"]
        self.assertEqual(gate["name"], "Build, format, test")
        for event, scope, expected in (
            ("pull_request", "clients", "success"),
            ("pull_request", "none", "skipped"),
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

    def test_selected_jobs_must_pass_and_the_rest_must_skip(self):
        gate = native["verify"]
        for targets, fork, required in (
            (coverage.ALL, "false", coverage.ALL),
            (coverage.ALL, "true", {"android", "desktop", "browser"}),
            ({"linux"}, "false", {"desktop"}),
            ({"ios"}, "false", {"ios"}),
            ({"android", "linux"}, "false", {"android", "desktop"}),
            ({"browser"}, "false", {"browser"}),
        ):
            results = {name: {"result": "success" if name in required else "skipped"} for name in gate["needs"]}

            def accepted():
                return passes(gate, TARGETS=json.dumps(sorted(targets)), RESULTS=json.dumps(results), FORK=fork)

            self.assertTrue(accepted())
            for job in results.values():
                original = job["result"]
                for status in ("cancelled", "failure", "skipped", "success"):
                    if status != original:
                        job["result"] = status
                        self.assertFalse(accepted())
                job["result"] = original

    def test_platform_boundaries(self):
        for path, expected in (
            ("src/Drover.Native/Platforms/iOS/IosAudio.cs", {"ios"}),
            ("src/Drover.Native/Platforms/WebAssembly/Fields.js", {"browser"}),
            ("src/Drover.Native/Platforms/Android/RunActivity.cs", {"android"}),
            ("src/Shared/Android/Shared.cs", {"android"}),
            ("src/Drover.Connector/ConnectorLoop.cs", {"desktop"}),
            ("src/Drover.Connector.Cli/Program.cs", set()),
            ("tests/Drover.Native.Desktop.Tests/Test.cs", {"desktop"}),
            ("src/Drover.Engine/Runs/Run.cs", {"linux"}),
            ("src/Drover.Server/Threads/Thread.cs", {"linux"}),
            ("tests/Drover.Server.Tests/RunTests.cs", set()),
            ("tests/Drover.Server.Tests/Support/MemorySandboxProvider.cs", coverage.ALL),
            ("src/Drover.Server/Security/SecurityHeaders.cs", coverage.ALL),
            ("src/Drover.Data/Repositories/SessionRepository.cs", coverage.ALL),
            ("src/Drover.Server/Program.cs", coverage.ALL),
            ("src/Drover.Contracts/Contract.cs", coverage.ALL),
            ("src/Drover.Native/Platforms/iOS/Directory.Build.targets", coverage.ALL),
            ("tests/Drover.Native.UITests/App/ScreenChecks.cs", coverage.ALL),
            ("src/Drover.Server/Drover.Server.csproj", coverage.ALL),
            ("unknown", coverage.ALL),
        ):
            self.assertEqual(coverage.affected(path), expected, path)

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
            Path(root, "scripts").mkdir()
            selector = Path(root, "scripts/native_coverage.py")
            selector.write_bytes(Path(coverage.__file__).read_bytes())
            server = Path(root, "src/Drover.Engine/Run.cs")
            server.parent.mkdir(parents=True)
            server.write_text("source")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            output = Path(root, "output")

            def plan(parent, fork="false"):
                output.write_text("")
                return subprocess.run(
                    ["bash", "-ec", ci["native-plan"]["steps"][-1]["run"]], cwd=root,
                    env={**os.environ, "BASE": parent, "GITHUB_OUTPUT": str(output),
                         "GITHUB_STEP_SUMMARY": str(Path(root, "summary")), "FORK": fork,
                         "GITHUB_EVENT_NAME": "pull_request"}, stdout=subprocess.DEVNULL,
                ).returncode

            Path(root, "docs").mkdir()
            Path(root, "docs", "diagram.png").touch()
            Path(root, "README.md").touch()
            git("add", ".")
            git("commit", "-qm", "docs")
            self.assertEqual(plan(base), 0)
            self.assertEqual(output.read_text(), "targets=[]\nscope=none\n")
            self.assertNotEqual(plan("wrong"), 0)
            base = git("rev-parse", "HEAD")
            git("mv", "src/Drover.Engine/Run.cs", "docs/source.md")
            git("commit", "-qm", "move code to docs")
            self.assertEqual(plan(base), 0)
            self.assertEqual(output.read_text(), 'targets=["linux"]\nscope=clients\n')

            def commit_and_check(expected, fork="false"):
                parent = git("rev-parse", "HEAD")
                git("add", "src", "scripts")
                git("commit", "-qm", "candidate")
                self.assertEqual(plan(parent, fork), 0)
                self.assertEqual(output.read_text(), f"targets={json.dumps(sorted(expected))}\nscope=clients\n")

            ios = Path(root, "src/Drover.Native/Platforms/iOS/Test.cs")
            ios.parent.mkdir(parents=True)
            ios.touch()
            commit_and_check({"ios"})
            ios.write_text("change")
            commit_and_check(coverage.ALL, "true")
            ios.unlink()
            server.write_text("mixed")
            commit_and_check({"ios", "linux"})
            server.unlink()
            server.symlink_to("other.cs")
            commit_and_check(coverage.ALL)
            selector.write_text('raise RuntimeError("changed selector must never execute")')
            commit_and_check(coverage.ALL)


if __name__ == "__main__":
    unittest.main()
