"""Offline tests for the Play internal build entry point, the upload client and the workflow rules."""

from __future__ import annotations

import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stderr
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ANDROID = TOOLS.parent
REPO = ANDROID.parent.parent
WORKFLOW = REPO / ".github" / "workflows" / "android-play-internal.yml"
COMPANION_WORKFLOW = WORKFLOW.with_name("android-companion-release.yml")
SCRIPT = TOOLS / "build-signed-aab.sh"

PUSH_NAMES = [
    "DROVER_ANDROID_PUSH_EXPO_PROJECT_ID",
    "DROVER_ANDROID_PUSH_FIREBASE_APP_ID",
    "DROVER_ANDROID_PUSH_FIREBASE_API_KEY",
    "DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID",
    "DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID",
]
SIGNING_NAMES = [
    "ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64",
    "ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD",
    "ANDROID_PLAY_UPLOAD_CERT_SHA256",
]


def load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, TOOLS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


upload = load("play_internal_upload", "play_internal_upload.py")
push = load("android_push_config", "android_push_config.py")


class FakePlay:
    """Records calls and answers like the Play edits API."""

    def __init__(self, existing=None, uploaded_code=7, fail_on=None):
        self.calls: list[tuple[str, str]] = []
        self.existing = existing or []
        self.uploaded_code = uploaded_code
        self.fail_on = fail_on

    def __call__(self, method, path, body=None, content_type="application/json"):
        self.calls.append((method, path))
        if self.fail_on == method:
            raise upload.PlayRequestError("boom")
        if method == "POST" and path.endswith("/edits"):
            return {"id": "edit1"}
        if method == "GET":
            return {"releases": [{"versionCodes": [str(code) for code in self.existing]}]}
        if "bundles" in path:
            return {"versionCode": self.uploaded_code}
        return {}

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


class UploadTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bundle = Path(directory.name) / "app.aab"
        self.bundle.write_bytes(b"bundle")

    def test_publishes_to_the_internal_track_and_commits(self):
        play = FakePlay(existing=[3])
        upload.publish(play, self.bundle, 7, "Internal 7", "completed")
        self.assertEqual(play.methods(), ["POST", "GET", "POST", "PUT", "POST"])
        self.assertTrue(play.calls[-1][1].endswith(":commit"))
        self.assertIn("/applications/ai.droverhand.client/edits", play.calls[0][1])
        self.assertTrue(any(path.endswith("/tracks/internal") for _, path in play.calls))

    def test_a_version_that_does_not_rise_fails_and_discards_the_edit(self):
        play = FakePlay(existing=[7])
        with self.assertRaises(upload.PlayRequestError):
            upload.publish(play, self.bundle, 7, "Internal 7", "completed")
        self.assertEqual(play.methods(), ["POST", "GET", "DELETE"])

    def test_a_mismatched_uploaded_version_fails_and_discards_the_edit(self):
        play = FakePlay(uploaded_code=9)
        with self.assertRaises(upload.PlayRequestError):
            upload.publish(play, self.bundle, 7, "Internal 7", "completed")
        self.assertEqual(play.methods()[-1], "DELETE")
        self.assertNotIn(":commit", play.calls[-1][1])

    def test_a_failed_track_update_discards_the_edit(self):
        play = FakePlay(fail_on="PUT")
        with self.assertRaises(upload.PlayRequestError):
            upload.publish(play, self.bundle, 7, "Internal 7", "completed")
        self.assertEqual(play.methods()[-1], "DELETE")

    def test_main_requires_a_token_and_never_prints_one(self):
        err = io.StringIO()
        with redirect_stderr(err), unittest.mock.patch.dict(os.environ, {}, clear=True):
            code = upload.main([str(self.bundle), "7", "Internal 7"])
        self.assertEqual(code, 1)
        self.assertIn("PLAY_ACCESS_TOKEN", err.getvalue())

    def test_main_rejects_a_missing_bundle_and_a_bad_status(self):
        env = {"PLAY_ACCESS_TOKEN": "token-value"}
        err = io.StringIO()
        with redirect_stderr(err), unittest.mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(upload.main([str(self.bundle.with_name("none.aab")), "7", "x"]), 1)
            with self.assertRaises(SystemExit):
                upload.main([str(self.bundle), "7", "x", "--status", "inProgress"])
        self.assertNotIn("token-value", err.getvalue())


class WorkflowRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text()

    def test_runs_on_develop_pushes_and_manual_dispatch_only(self):
        triggers = self.text.split("\npermissions:", 1)[0]
        self.assertIn("workflow_dispatch:", triggers)
        self.assertRegex(triggers, r"(?m)^  push:\n    branches: \[develop\]$")
        self.assertEqual(triggers.count("branches:"), 1)
        for forbidden in ("pull_request", "schedule:", "workflow_run", "tags:"):
            self.assertNotIn(forbidden, triggers)

    def test_sdk_manager_uses_the_base_api_37_package(self):
        self.assertIn("platforms;android-37.0 ", self.text)

    def test_push_runs_use_the_manual_defaults(self):
        self.assertIn("OFFSET: ${{ inputs.version_code_offset || '0' }}", self.text)
        self.assertIn("RELEASE_STATUS: ${{ inputs.release_status || 'completed' }}", self.text)

    def test_a_newer_merge_does_not_cancel_an_upload_in_progress(self):
        self.assertRegex(self.text, r"(?ms)^concurrency:\n\s+group: android-play-internal\n\s+cancel-in-progress: false$")

    def test_permissions_start_from_none_and_are_minimal(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")
        job = self.text.split("jobs:", 1)[1]
        self.assertRegex(job, r"permissions:\n\s+contents: read\n\s+id-token: write")
        self.assertNotIn("write-all", self.text)
        self.assertEqual(self.text.count("id-token: write"), 2)
        play, publisher = self.text.split("\n  prerelease:")
        self.assertNotIn("contents: write", play)
        self.assertNotIn("id-token:", publisher)
        self.assertNotIn("environment:", publisher)
        # The publisher checks out only to run the asset check, and never keeps the token in git.
        self.assertEqual(publisher.count("checkout@"), 1)
        self.assertRegex(publisher, r"checkout@\S+ # v\S+\n        with:\n          persist-credentials: false\n")
        self.assertNotIn("secrets: inherit", self.text)

    def test_runs_on_a_github_hosted_runner_in_the_play_environment(self):
        self.assertIn("runs-on: ubuntu-24.04", self.text)
        self.assertNotIn("self-hosted", self.text)
        self.assertIn("environment: android-play-internal", self.text)

    def test_every_action_is_pinned_to_a_full_sha_with_a_version_comment(self):
        uses = re.findall(r"(?m)^\s*- uses: (\S+)(.*)$", self.text)
        self.assertGreaterEqual(len(uses), 4)
        for reference, rest in uses:
            self.assertRegex(reference, r"@[0-9a-f]{40}$", reference)
            self.assertRegex(rest.strip(), r"^# v\d", reference)

    def test_builds_through_the_shared_script_and_uploads_through_the_shared_client(self):
        self.assertIn("run: client/android/tools/build-signed-aab.sh", self.text)
        self.assertIn("client/android/tools/play_internal_upload.py", self.text)
        for gradle in ("gradlew", "bundleRelease", "jarsigner", "keytool"):
            self.assertNotIn(gradle, self.text)

    def test_every_environment_input_is_wired_from_the_environment(self):
        for name in PUSH_NAMES + SIGNING_NAMES[:2]:
            self.assertIn(f"{name}: ${{{{ secrets.{name} }}}}", self.text)
        self.assertIn("ANDROID_PLAY_UPLOAD_CERT_SHA256: ${{ vars.ANDROID_PLAY_UPLOAD_CERT_SHA256 }}", self.text)
        self.assertIn("workload_identity_provider: ${{ vars.ANDROID_PLAY_WIF_PROVIDER }}", self.text)
        self.assertIn("service_account: ${{ vars.ANDROID_PLAY_SERVICE_ACCOUNT }}", self.text)
        self.assertIn("create_credentials_file: false", self.text)
        self.assertNotIn("credentials_json", self.text)

    def test_the_version_code_rises_with_the_run_number(self):
        self.assertIn("github.run_number", self.text)
        self.assertIn("RUN_NUMBER + OFFSET", self.text)

    def test_untrusted_context_never_reaches_a_shell_directly(self):
        # A run block ends at the next step or at the next job, whose keys are not shell.
        blocks = re.findall(r"(?ms)^\s+run: \|?\n?(.*?)(?=^\s+- |^  \S|\Z)", self.text)
        self.assertEqual(len(blocks), self.text.count(" run: "))
        for block in blocks:
            self.assertNotIn("${{", block)
        self.assertNotIn("run: ${{", self.text)


class DistributionGateTest(unittest.TestCase):
    """The signed build may run at any time. Nothing reaches Play before the preflight passes."""

    BUILD = "tools/build-signed-aab.sh"
    GATE = "tools/preflight-distribution.py"
    AUTH = "google-github-actions/auth@"
    UPLOAD = "tools/play_internal_upload.py"

    @classmethod
    def setUpClass(cls):
        cls.lines = [line for line in WORKFLOW.read_text().splitlines() if not line.lstrip().startswith("#")]
        build = "\n".join(cls.lines).split("\n  play-apk:")[0]
        cls.steps = re.split(r"(?m)^      - ", build.split("    steps:\n", 1)[1])[1:]

    def position(self, marker):
        found = [index for index, step in enumerate(self.steps) if marker in step]
        self.assertEqual(len(found), 1, marker)
        return found[0]

    def test_the_preflight_runs_after_the_build_and_before_the_play_sign_in(self):
        order = [self.position(marker) for marker in (self.BUILD, self.GATE, self.AUTH, self.UPLOAD)]
        self.assertEqual(order, sorted(order))

    def test_no_step_can_outlive_a_failed_preflight(self):
        for step in self.steps:
            self.assertNotRegex(step, r"(?m)^\s*(if|continue-on-error|shell):", step.splitlines()[0])
        self.assertNotIn("continue-on-error", "\n".join(self.lines))
        # Only the first job can upload to Play. The prerelease requires all three builds.
        jobs = "\n".join(self.lines).split("\njobs:\n", 1)[1]
        self.assertEqual(re.findall(r"(?m)^  (\S+):$", jobs), ["play-internal", "play-apk", "prerelease", "companion"])
        self.assertEqual(jobs.count(self.UPLOAD), 1)
        self.assertIn("needs: play-internal\n    if: github.event_name == 'push'", jobs)
        self.assertEqual(re.findall(r"(?m)^    needs: (.+)$", jobs), ["play-internal", "[play-internal, play-apk, companion]"])
        self.assertNotIn("always()", jobs)

    def test_the_preflight_result_is_the_step_result(self):
        command = self.steps[self.position(self.GATE)].split("run: |\n", 1)[1]
        for escape in ("||", "&", ";", "| ", "set +e", "exit "):
            self.assertNotIn(escape, command)
        self.assertIn('--version-name "$VERSION_NAME"', command)
        self.assertTrue(command.rstrip().endswith('--play-internal'), command)

    def test_the_preflight_reads_the_packages_that_the_build_writes(self):
        gate = self.steps[self.position(self.GATE)]
        for path in ("apk/release/app-release.apk", "bundle/release/app-release.aab"):
            self.assertIn(path, gate)
        self.assertIn("bundle/release/app-release.aab", self.steps[self.position(self.UPLOAD)])
        self.assertIn("DROVER_ANDROID_VERSION_NAME: ${{ steps.version.outputs.name }}",
                      self.steps[self.position(self.BUILD)])

    def test_no_other_workflow_uploads_to_play(self):
        for path in WORKFLOW.parent.glob("*.y*ml"):
            if path != WORKFLOW:
                for marker in ("play_internal_upload", "androidpublisher", "upload-google-play"):
                    self.assertNotIn(marker, path.read_text(), path.name)

    def test_the_signed_bundle_is_not_published_as_a_build_artifact(self):
        text = "\n".join(self.lines)
        build, downstream = text.split("\n  play-apk:")
        for publisher in ("gh release", "action-gh-release"):
            self.assertNotIn(publisher, build)
        # The build job publishes one artifact: the staged APK and its checksum. Both steps sit
        # between the preflight and the Play sign-in, so a staging failure never follows a Play commit.
        artifact = self.steps[self.position("upload-artifact@")]
        order = [self.position(marker) for marker in
                 (self.GATE, "tools/stage-direct-apk.sh", "upload-artifact@", self.AUTH, self.UPLOAD)]
        self.assertEqual(order, list(range(order[0], order[0] + 5)))
        self.assertEqual(order[-1], len(self.steps) - 1)
        self.assertIn("name: direct-apk\n", artifact)
        self.assertIn("path: |\n            direct-apk/*.apk\n            direct-apk/*.apk.sha256\n", artifact)
        self.assertIn("if-no-files-found: error", artifact)
        for forbidden in (".aab", "bundle", "outputs", "p12", "properties"):
            self.assertNotIn(forbidden, artifact)
        self.assertNotIn(".aab", downstream)
        self.assertIn("play-apk/*.apk\n            play-apk/*.apk.sha256", downstream)
        self.assertIn('--target "$GITHUB_SHA" --prerelease --latest=false', downstream)
        self.assertLess(downstream.index("download-play-apk.sh"), downstream.index("upload-artifact"))

    def test_the_prerelease_publishes_all_three_apks_or_nothing(self):
        text = "\n".join(self.lines)
        publisher = text.split("\n  prerelease:")[1].split("\n  companion:")[0]
        for artifact in ("direct-apk", "play-apk", "signed-companion-apk"):
            self.assertIn(f"name: {artifact}\n          path: release-assets\n", publisher)
        self.assertEqual(publisher.count("download-artifact@"), 3)
        check = publisher.index('tools/check-release-assets.sh release-assets "$VERSION_CODE" \\\n'
                                '            "$DIRECT_SHA256" "$PLAY_SHA256" "$COMPANION_SHA256"\n')
        # The expected digests come from job outputs, which no other job of the run can change.
        for wiring in ("DIRECT_SHA256: ${{ needs.play-internal.outputs.direct_sha256 }}",
                       "PLAY_SHA256: ${{ needs.play-apk.outputs.sha256 }}",
                       "COMPANION_SHA256: ${{ needs.companion.outputs.apk_sha256 }}"):
            self.assertIn(wiring, publisher)
        self.assertIn("      direct_sha256: ${{ steps.direct.outputs.sha256 }}\n", text)
        self.assertIn("    outputs:\n      sha256: ${{ steps.apk.outputs.sha256 }}\n", text)
        called = COMPANION_WORKFLOW.read_text()
        self.assertIn("        value: ${{ jobs.sign.outputs.apk_sha256 }}\n", called)
        self.assertIn("      apk_sha256: ${{ steps.sign.outputs.sha256 }}\n", called)
        self.assertEqual(text.count('echo "sha256=$digest" >> "$GITHUB_OUTPUT"'), 2)
        self.assertEqual(called.count('echo "sha256=$digest" >> "$GITHUB_OUTPUT"'), 1)
        self.assertLess(publisher.rindex("download-artifact@"), check)
        self.assertLess(check, publisher.index("GH_TOKEN"))
        self.assertEqual(publisher.count("gh release create"), 1)
        self.assertLess(check, publisher.index("gh release create"))
        # The companion updater skips prereleases whose tag does not start with android-v.
        self.assertIn('gh release create "android-play-v0.1.0-internal.$VERSION_CODE" \\\n'
                      '            "$direct" "$direct.sha256" "$play" "$play.sha256" "$companion" "$companion.sha256" \\\n',
                      publisher)
        for name in ('direct="droverhand-direct-$VERSION_CODE.apk"', 'play="droverhand-play-$VERSION_CODE.apk"',
                     "companion=droverhand-companion.apk"):
            self.assertIn(name, publisher)
        for step in re.split(r"(?m)^      - ", publisher)[1:]:
            self.assertNotRegex(step, r"(?m)^\s*(if|continue-on-error):", step.splitlines()[0])
        self.assertNotRegex(publisher, r"(?m)^    if:")

    def test_the_companion_is_built_by_the_release_workflow_on_each_merge(self):
        text = "\n".join(self.lines)
        companion = text.split("\n  companion:")[1]
        self.assertIn("uses: ./.github/workflows/android-companion-release.yml", companion)
        self.assertIn("if: github.repository_id == '1453320200' && github.event_name == 'push'", companion)
        self.assertNotIn("needs:", companion)
        self.assertRegex(companion, r"permissions:\n      contents: write[^\n]*\n")
        # Nothing is passed in: the signing job reads its keystore from its own environment.
        self.assertNotIn("secrets", companion)
        called = COMPANION_WORKFLOW.read_text()
        triggers = called.split("\npermissions:", 1)[0]
        # The Play workflow is the only way in: a second run counter could publish a lower version.
        self.assertEqual(re.findall(r"(?m)^  (\w+):$", triggers.split("\non:\n", 1)[1]), ["workflow_call"])
        for forbidden in ("workflow_dispatch", "push:", "pull_request", "schedule:", "workflow_run"):
            self.assertNotIn(forbidden, triggers.split("\non:\n", 1)[1])
        self.assertIn("name: signed-companion-apk\n          path: release/*\n"
                      "          if-no-files-found: error\n          retention-days: 30\n          overwrite: true\n", called)
        self.assertNotIn("secrets:", triggers)
        self.assertIn("environment: android-preview", called)
        for name in ("ANDROID_KEYSTORE_BASE64", "ANDROID_KEYSTORE_PASSWORD"):
            self.assertIn(f"{name}: ${{{{ secrets.{name} }}}}", called)
        self.assertIn("name: signed-companion-apk\n          path: release/*\n", called)
        self.assertIn("release/droverhand-companion.apk", called)
        self.assertIn("gh release upload companion release/* --clobber", called)


class RepositoryRulesTest(unittest.TestCase):
    def test_example_files_name_the_same_inputs_as_the_tools(self):
        push_example = (ANDROID / "push.properties.example").read_text()
        for key in push.FIELDS:
            self.assertRegex(push_example, rf"(?m)^{key}=")
        for _, (env_name, _) in push.FIELDS.items():
            self.assertIn(env_name, push_example)
        signing = (ANDROID / "play-signing.properties.example").read_text()
        for key in ("keystoreFile", "keystorePassword", "keyAlias", "certSha256"):
            self.assertRegex(signing, rf"(?m)^{key}=")

    def test_the_example_placeholders_cannot_build(self):
        with self.assertRaises(push.PushConfigError):
            push.resolve_push_config(properties=ANDROID / "push.properties.example", environ={})

    def test_real_inputs_are_gitignored_and_examples_are_not(self):
        ignored = (ANDROID / ".gitignore").read_text().split()
        self.assertIn("play-signing.properties", ignored)
        self.assertIn("push.properties", ignored)
        self.assertNotIn("push.properties.example", ignored)

    def test_the_script_keeps_upload_out_of_local_builds(self):
        text = SCRIPT.read_text()
        for forbidden in ("androidpublisher", "PLAY_ACCESS_TOKEN", "play_internal_upload"):
            self.assertNotIn(forbidden, text)
        self.assertIn("--require-configured", text)
        self.assertIn("--require-push", text)
        self.assertIn("--require-signed", text)

    def test_the_script_is_tracked_with_lf_endings(self):
        self.assertNotIn(b"\r", SCRIPT.read_bytes())


def keytool() -> str | None:
    java_home = os.environ.get("JAVA_HOME")
    candidates = [Path(java_home) / "bin" / "keytool"] if java_home else []
    found = shutil.which("keytool")
    return str(candidates[0]) if candidates and candidates[0].exists() else found


@unittest.skipUnless(shutil.which("bash") and keytool(), "needs bash and a JDK keytool")
class ScriptBehaviourTest(unittest.TestCase):
    """Runs the real script against a stub gradlew, so the checks before Gradle are exercised."""

    PASSWORD = "unit-test-password"

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        cls.android = root / "android"
        shutil.copytree(TOOLS, cls.android / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        stub = cls.android / "gradlew"
        stub.write_bytes(b'#!/usr/bin/env bash\necho "gradle-stub-reached $*"\nexit 7\n')
        stub.chmod(0o755)
        cls.store = root / "upload.p12"
        subprocess.run(
            [keytool(), "-genkeypair", "-alias", "droverhand-play-upload", "-keyalg", "RSA", "-keysize", "2048",
             "-validity", "2", "-storetype", "PKCS12", "-keystore", str(cls.store), "-storepass", cls.PASSWORD,
             "-dname", "CN=unit test"],
            check=True, capture_output=True,
        )
        listing = subprocess.run(
            [keytool(), "-list", "-v", "-keystore", str(cls.store), "-storepass", cls.PASSWORD],
            check=True, capture_output=True, text=True,
        ).stdout
        cls.sha256 = re.search(r"SHA256:\s*([0-9A-F:]+)", listing).group(1).replace(":", "").lower()

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def environment(self, **overrides) -> dict[str, str]:
        test_values = load("test_push_config", "test-push-config.py")
        env = {key: value for key, value in os.environ.items() if not key.startswith(("DROVER_", "ANDROID_PLAY_"))}
        env.update(test_values.as_environ(test_values.make_values()))
        env["JAVA_HOME"] = str(Path(keytool()).resolve().parent.parent)
        env.update(
            ANDROID_PLAY_UPLOAD_KEYSTORE_FILE=str(self.store),
            ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD=self.PASSWORD,
            ANDROID_PLAY_UPLOAD_CERT_SHA256=self.sha256,
            DROVER_ANDROID_VERSION_CODE="12",
        )
        env.update({key: value for key, value in overrides.items() if value is not None})
        for key in [key for key, value in overrides.items() if value is None]:
            env.pop(key, None)
        return env

    def run_script(self, **overrides):
        result = subprocess.run(
            [shutil.which("bash"), "tools/build-signed-aab.sh"],
            env=self.environment(**overrides), capture_output=True, text=True, cwd=self.android,
        )
        return result.returncode, result.stdout + result.stderr

    def test_complete_inputs_reach_gradle(self):
        code, output = self.run_script()
        self.assertEqual(code, 7)
        self.assertIn("gradle-stub-reached", output)
        self.assertIn(":app:bundleRelease :app:assembleRelease", output)
        self.assertNotIn(self.PASSWORD, output)

    def gradle_failure(self, reason, retry_code=9):
        stub = self.android / "gradlew"
        original = stub.read_bytes()
        self.addCleanup(stub.write_bytes, original)
        stub.write_text(
            '#!/usr/bin/env bash\n'
            'echo "gradle-stub-reached $*"\n'
            'echo "$TEST_GRADLE_FAILURE" >&2\n'
            'if [[ "$*" == *"-Pdrover.centralMirror=true"* ]]; then exit "$TEST_RETRY_CODE"; fi\n'
            'exit 7\n'
        )
        return self.run_script(TEST_GRADLE_FAILURE=reason, TEST_RETRY_CODE=str(retry_code))

    def test_maven_throttle_retries_the_same_build_once_and_propagates_failure(self):
        code, output = self.gradle_failure(
            "Could not GET 'https://repo.maven.apache.org/maven2/org/ow2/asm/asm/9.9/asm-9.9.pom'. "
            "Received status code 429 from server: Too Many Requests"
        )
        attempts = [line for line in output.splitlines() if line.startswith("gradle-stub-reached")]
        self.assertEqual(code, 9, output)
        self.assertEqual(len(attempts), 2)
        self.assertNotIn("centralMirror", attempts[0])
        self.assertIn("-Pdrover.centralMirror=true", attempts[1])
        for attempt in attempts:
            self.assertIn(":app:bundleRelease :app:assembleRelease", attempt)
            self.assertIn("-Pdrover.versionCode=12", attempt)
        self.assertNotIn(self.PASSWORD, output)

    def test_a_successful_retry_still_has_to_pass_bundle_verification(self):
        code, output = self.gradle_failure(
            "Could not HEAD 'https://repo.maven.apache.org/maven2/example.jar'. "
            "Received status code 429 from server: Too Many Requests",
            retry_code=0,
        )
        self.assertEqual(output.count("gradle-stub-reached"), 2)
        self.assertNotEqual(code, 0)
        self.assertIn("Release package was not found", output)

    def test_other_download_failures_do_not_switch_repositories(self):
        for reason in (
            "Could not GET 'https://repo.maven.apache.org/maven2/x'. Received status code 404",
            "Could not GET 'https://dl.google.com/x'. Received status code 429",
        ):
            with self.subTest(reason=reason):
                code, output = self.gradle_failure(reason)
                self.assertEqual(code, 7)
                self.assertEqual(output.count("gradle-stub-reached"), 1)

    def test_missing_push_configuration_fails_before_gradle(self):
        env = {name: None for name in PUSH_NAMES}
        code, output = self.run_script(**env)
        self.assertEqual(code, 1)
        self.assertIn("Push configuration is required", output)
        self.assertNotIn("gradle-stub-reached", output)

    def test_partial_push_configuration_fails_before_gradle(self):
        code, output = self.run_script(DROVER_ANDROID_PUSH_FIREBASE_API_KEY=None)
        self.assertEqual(code, 1)
        self.assertNotIn("gradle-stub-reached", output)

    def test_a_different_certificate_fails_before_gradle(self):
        code, output = self.run_script(ANDROID_PLAY_UPLOAD_CERT_SHA256="a" * 64)
        self.assertEqual(code, 1)
        self.assertIn("does not match", output)
        self.assertNotIn("gradle-stub-reached", output)

    def test_a_wrong_password_fails_without_printing_it(self):
        code, output = self.run_script(ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD="not-the-password")
        self.assertEqual(code, 1)
        self.assertNotIn("not-the-password", output)

    def test_a_missing_or_bad_version_code_fails(self):
        for value in (None, "0", "-3", "1.5", "abc"):
            code, _ = self.run_script(DROVER_ANDROID_VERSION_CODE=value)
            self.assertEqual(code, 1, value)

    def test_a_malformed_certificate_fingerprint_fails(self):
        code, _ = self.run_script(ANDROID_PLAY_UPLOAD_CERT_SHA256="abc")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
