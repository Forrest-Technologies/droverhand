#!/usr/bin/env python3
"""Exercise the apple-preview workflow and its scripts with synthetic inputs. See signing_fixtures.py."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from signing_fixtures import FINGERPRINT, MACHO, REPO, SigningCase


WORKFLOWS = REPO / ".github" / "workflows"
PROTECTED = {
    "protection_rules": [{"type": "branch_policy"}, {"type": "required_reviewers", "reviewers": [{"type": "User"}]}]
}
DEVELOP = {"branch_policies": [{"name": "develop", "type": "branch"}]}
GH = """#!/bin/sh
case "$2" in
  */deployment-branch-policies) file=policies ;;
  *) file=environment ;;
esac
exec cat "{root}/$file.json"
"""


def encoded(value: bytes) -> str:
    return base64.b64encode(value).decode()


class PreviewCase(SigningCase):
    def setUp(self):
        super().setUp()
        shutil.copy(REPO / "client" / "package.json", self.repo / "client")
        shutil.copy(REPO / "client" / "apple" / "hermes-ios.sha256", self.apple)
        self.fakes = self.root / "bin"


class PlanTest(PreviewCase):
    identity_kind = "Apple Distribution"

    def setUp(self):
        super().setUp()
        path = self.fakes / "gh"
        path.write_text(GH.format(root=self.root))
        path.chmod(0o755)
        self.settings(PROTECTED, DEVELOP)

    def settings(self, environment, policies):
        (self.root / "environment.json").write_text(json.dumps(environment))
        (self.root / "policies.json").write_text(json.dumps(policies))

    def review_mac(self):
        pins = dict(reversed(line.split()) for line in (self.apple / "frameworks.sha256").read_text().splitlines())
        (self.apple / "notices" / "catalyst-slice-review.json").write_text(json.dumps({
            "slice": "ios-arm64_x86_64-maccatalyst",
            "frameworks": pins,
            "review": "https://github.com/Forrest-Technologies/droverhand/issues/1",
        }))

    def plan(self, event="push", ref="refs/heads/develop", run="1", **env):
        output = self.root / "output"
        output.write_text("")
        result = self.run_tool(
            sys.executable, self.tools / "apple_preview.py", "plan",
            GITHUB_EVENT_NAME=event, GITHUB_REF=ref, GITHUB_RUN_NUMBER=run,
            GITHUB_REPOSITORY="sample/repository", GITHUB_OUTPUT=str(output),
            GITHUB_STEP_SUMMARY=str(self.root / "summary"), **env,
        )
        return result, dict(line.split("=", 1) for line in output.read_text().splitlines())

    def test_closed_reviews_skip_the_release_and_name_every_gate(self):
        review = self.reopen_reviews()
        result, outputs = self.plan()
        self.assert_passes(result)
        self.assertEqual((outputs["builds"], outputs["release_ios"], outputs["release_mac"]), ("[]", "false", "false"))
        self.assertIn(review, (self.root / "summary").read_text())

    def test_complete_ios_approvals_release_ios_and_leave_the_mac_closed(self):
        self.reopen_reviews()
        shutil.copy(REPO / "client/apple/README.md", self.apple)
        printed = self.run_tool(sys.executable, self.tools / "apple_preview.py", "scopes")
        self.assert_passes(printed)
        digests = dict(re.findall(r"^ios (\S+) scope (\w{64})$", printed.stdout, re.MULTILINE))
        today = datetime.now(timezone.utc).date()
        link = "https://github.com/Forrest-Technologies/droverhand/pull/1#pullrequestreview-"
        path = self.apple / "notices" / "preview-approvals.json"
        record = json.loads(path.read_text())
        for name, entry in record["decisions"]["ios"].items():
            evidence = {"date": str(today), "scope": digests[name]}
            entry["approvals"] = [
                {"maintainer": login, "link": f"{link}{index}", **evidence}
                for index, login in enumerate(("VelocityLabs", "steven-forresttechnologies"), 1)
            ]
            if "counsel" in entry:
                entry["counsel"] = {
                    "link": f"{link}3", "exposure": "resolved", "distributingEntities": ["Sample entity"], **evidence
                }
                entry["replacement"] = {"owner": "sample", "reviewBy": str(today + timedelta(days=30))}
        path.write_text(json.dumps(record))
        self.review_mac()
        result, outputs = self.plan()
        self.assert_passes(result)
        self.assertEqual((outputs["builds"], outputs["release_ios"], outputs["release_mac"]), ('["ios"]', "true", "false"))
        self.assertIn("mac distribution is closed. 4 license gates remain", result.stdout)

    def test_an_ios_review_does_not_release_the_mac(self):
        result, outputs = self.plan()
        self.assert_passes(result)
        self.assertEqual((outputs["builds"], outputs["release_ios"], outputs["release_mac"]), ('["ios"]', "true", "false"))
        self.assertIn("catalyst-slice-review.json must link", result.stdout)
        self.review_mac()
        result, outputs = self.plan()
        self.assert_passes(result)
        self.assertEqual((outputs["builds"], outputs["release_mac"]), ('["ios", "mac"]', "true"))

    def test_the_version_passes_every_released_mac_preview(self):
        _, outputs = self.plan(run="7")
        marketing = json.loads((REPO / "client/package.json").read_text())["version"]
        self.assertEqual(
            {key: outputs[key] for key in ("version", "build", "mac_version")},
            {"version": marketing, "build": "107", "mac_version": f"{marketing}-preview.107"},
        )
        self.assert_refused(self.plan(run="99999")[0], "largest Mac preview number")
        self.assert_refused(self.plan(run="0")[0], "positive integer")

    def test_a_manual_run_never_releases(self):
        self.review_mac()
        for ref in ("refs/heads/develop", "refs/heads/feat/sample"):
            result, outputs = self.plan(event="workflow_dispatch", ref=ref)
            self.assert_passes(result)
            self.assertEqual(
                (outputs["builds"], outputs["release_ios"], outputs["release_mac"]), ('["ios", "mac"]', "false", "false")
            )
        self.assert_refused(self.plan(event="pull_request")[0], "Nothing here runs")
        self.assert_refused(self.plan(ref="refs/heads/main")[0], "Nothing here runs")

    def test_an_unprotected_environment_fails_an_open_release(self):
        tag = {"name": "v*-ios-preview.*", "type": "tag"}
        cases = (
            ({"protection_rules": [{"type": "branch_policy"}]}, DEVELOP, "no required reviewer"),
            ({"protection_rules": [{"type": "required_reviewers", "reviewers": []}]}, DEVELOP, "no required reviewer"),
            (PROTECTED, {"branch_policies": []}, "found nothing"),
            (PROTECTED, {"branch_policies": [*DEVELOP["branch_policies"], tag]}, "found branch develop, tag v*"),
        )
        for environment, policies, message in cases:
            with self.subTest(message):
                self.settings(environment, policies)
                result, outputs = self.plan()
                self.assert_refused(result, message)
                self.assertEqual(outputs, {})
        (self.root / "environment.json").unlink()
        self.assert_refused(self.plan()[0], "could not be read")
        self.reopen_reviews()
        self.assert_passes(self.plan()[0])

    def test_a_malformed_push_configuration_fails_the_run(self):
        self.assert_refused(
            self.plan(DROVER_APPLE_EXPO_PROJECT_ID="sample", DROVER_APPLE_APS_ENVIRONMENT="production")[0],
            "must be an Expo project UUID",
        )
        project = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        result, _ = self.plan(DROVER_APPLE_EXPO_PROJECT_ID=project, DROVER_APPLE_APS_ENVIRONMENT="production")
        self.assertIn("push on", result.stdout)
        result, _ = self.plan(DROVER_APPLE_EXPO_PROJECT_ID="", DROVER_APPLE_APS_ENVIRONMENT="")
        self.assertIn("push off", result.stdout)


class ProvisionTest(PreviewCase):
    def setUp(self):
        super().setUp()
        self.served = self.root / "served"
        self.served.mkdir()
        path = self.fakes / "curl"
        path.write_text(f'#!/bin/bash\nfor last; do :; done\ncp "{self.served}/$(basename "$last")" "$last"\n')
        path.chmod(0o755)
        pins = []
        for name, entry in (("core.tar.gz", "React"), ("dependencies.tar.gz", "packages"), ("hermes.tar.gz", "LICENSE")):
            with tarfile.open(self.served / name, "w:gz") as archive:
                archive.addfile(tarfile.TarInfo(entry), io.BytesIO())
            pins.append(f"{hashlib.sha256((self.served / name).read_bytes()).hexdigest()}  {name}\n")
        (self.apple / "frameworks.sha256").write_text("".join(pins))
        framework = self.sdk / "local/hermesvm.xcframework/ios-arm64/hermesvm.framework"
        framework.mkdir(parents=True)
        (framework / "hermesvm").write_bytes(MACHO)
        (framework / "Info.plist").write_text("sample")
        self.name = (self.apple / "hermes-ios.sha256").read_text().split()[1]

    def tool(self, *arguments):
        return self.run_tool(sys.executable, self.tools / "provision_sdk.py", *arguments)

    def test_pack_then_fetch_restores_the_pinned_tree(self):
        refused = self.tool("pack-hermes", self.sdk, self.served)
        self.assert_refused(refused, "not the value in hermes-ios.sha256")
        digest = re.search(r"archive is (\w{64})", refused.stderr)[1]
        (self.apple / "hermes-ios.sha256").write_text(f"{digest}  {self.name}\n")
        (self.sdk / "local/hermesvm.xcframework/ios-arm64/hermesvm.framework/Info.plist").touch()
        self.assert_passes(self.tool("pack-hermes", self.sdk, self.served))
        target = self.root / "fetched"
        self.assert_passes(self.tool("fetch", target))
        for path in ("core/React", "dependencies/packages", "hermes/LICENSE"):
            self.assertTrue((target / path).exists(), path)
        restored = target / "local/hermesvm.xcframework/ios-arm64/hermesvm.framework/hermesvm"
        self.assertEqual(restored.read_bytes(), MACHO)

    def test_changed_inputs_are_not_unpacked(self):
        (self.served / "dependencies.tar.gz").write_text("changed")
        target = self.root / "fetched"
        self.assert_refused(self.tool("fetch", target), "dependencies.tar.gz does not match its committed SHA-256")
        self.assertFalse((target / "dependencies").exists())
        binary = self.sdk / "local/hermesvm.xcframework/ios-arm64/hermesvm.framework/hermesvm"
        binary.write_bytes(MACHO + b"changed")
        self.assert_refused(self.tool("pack-hermes", self.sdk, self.served), "not the audited iOS rebuild")


class SignTest(PreviewCase):
    identity_kind = "Apple Distribution"
    SECRETS = {
        "CERTIFICATE_BASE64": encoded(b"synthetic archive"),
        "CERTIFICATE_PASSWORD": "synthetic password",
        "PROFILE_BASE64": encoded(b"synthetic profile"),
        "NOTARY_KEY_BASE64": encoded(b"synthetic key"),
        "NOTARY_KEY_ID": "SAMPLE",
        "NOTARY_ISSUER_ID": "sample-issuer",
    }

    def setUp(self):
        super().setUp()
        self.env |= {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"}
        # The real signers have their own tests. Here they record what they were given.
        for name, position in (("sign-testflight.sh", 3), ("sign-catalyst.sh", 3), ("notarize-catalyst.sh", 0)):
            check = f'cat "${{{position}}}" >> "{self.root}/profile"\n' if position else ""
            (self.tools / name).write_text(
                f'#!/bin/bash\nset -eu\nprintf "%s\\n" "{name}" "$@" >> "{self.root}/signed"\n{check}'
                f'env >> "{self.root}/environment"\n'
            )

    def sign(self, *arguments, drop=None, **env):
        secrets = {key: value for key, value in self.SECRETS.items() if key != drop}
        return self.run_tool(self.tools / "ci-sign.sh", *arguments, **{**secrets, **env})

    def recorded(self):
        path = self.root / "signed"
        return path.read_text().splitlines() if path.exists() else []

    def assert_cleaned(self):
        keychains = [call[-1] for call in self.calls("security") if call[0] == "create-keychain"]
        self.assertEqual(self.calls("security")[-1], ["delete-keychain", keychains[-1]])
        self.assertFalse(Path(keychains[-1]).parent.exists())

    def test_ios_signs_with_a_temporary_keychain_and_removes_it(self):
        self.assert_passes(self.sign("ios", "0.1.0", "107", "out"))
        name, version, build, _, identity, keychain, output = self.recorded()
        self.assertEqual(
            (name, version, build, identity, output), ("sign-testflight.sh", "0.1.0", "107", FINGERPRINT, "out")
        )
        self.assertIn(["create-keychain", keychain], [[call[0], call[-1]] for call in self.calls("security")])
        self.assertIn("synthetic profile", (self.root / "profile").read_text())
        for name in ("CERTIFICATE_BASE64", "CERTIFICATE_PASSWORD", "PROFILE_BASE64"):
            self.assertNotIn(self.SECRETS[name], (self.root / "environment").read_text())
        self.assert_cleaned()

    def test_mac_notarizes_with_a_credential_from_the_same_keychain(self):
        (self.tools / "catalyst_signing.py").write_text("")
        self.state["identities"] = self.listing("Developer ID Application")
        result = self.sign("mac", "0.1.0-preview.107", "out")
        self.assert_passes(result)
        signed = self.recorded()
        keychain = signed[5]
        self.assertEqual(signed[0], "sign-catalyst.sh")
        self.assertEqual(signed[-3:], ["drover-notary", "out", keychain])
        store = self.calls("xcrun")[0]
        self.assertEqual(store[:3], ["notarytool", "store-credentials", "drover-notary"])
        self.assertEqual(store[store.index("--keychain") + 1], keychain)
        self.assertNotIn(self.SECRETS["CERTIFICATE_PASSWORD"], result.stdout + result.stderr)
        self.assert_cleaned()

    def test_missing_material_and_wrong_identities_are_refused(self):
        self.assert_refused(self.sign("ios", "0.1.0", "107", "out", drop="PROFILE_BASE64"), "PROFILE_BASE64 is empty")
        self.assertEqual(self.calls("security"), [])
        for listing in (self.listing("Apple Development"), self.listing() + self.listing()):
            self.state["identities"] = listing
            self.assert_refused(self.sign("ios", "0.1.0", "107", "out"), "exactly one valid Apple Distribution")
            self.assert_cleaned()
        self.assertEqual(self.recorded(), [])

    def test_a_closed_gate_or_another_machine_stops_before_any_secret_is_used(self):
        self.assert_refused(self.sign("ios", "0.1.0", "107", "out", RUNNER_ENVIRONMENT="self-hosted"), "GitHub-hosted")
        self.assert_refused(self.sign("mac", "0.1.0", "out"), "catalyst-slice-review.json must link")
        review = self.reopen_reviews()
        self.assert_refused(self.sign("ios", "0.1.0", "107", "out"), review)
        self.assertEqual(self.calls("security"), [])


class UploadTest(PreviewCase):
    KEY = {"IOS_ASC_KEY_BASE64": encoded(b"synthetic key"), "IOS_ASC_KEY_ID": "SAMPLE1", "IOS_ASC_ISSUER_ID": "sample"}

    def setUp(self):
        super().setUp()
        self.ipa = self.root / "drover-ios-0.1.0-107.ipa"
        self.ipa.write_bytes(b"synthetic")
        Path(f"{self.ipa}.sha256").write_text(f"{hashlib.sha256(b'synthetic').hexdigest()}  {self.ipa.name}\n")

    def upload(self, **env):
        return self.run_tool(self.tools / "upload-testflight.sh", self.ipa, **{**self.KEY, **env})

    def test_uploads_only_a_checked_ipa(self):
        self.assert_refused(self.upload(), "Not an IPA")
        self.assertEqual(self.calls("xcrun"), [])
        (self.tools / "testflight_signing.py").write_text("")
        self.assert_passes(self.upload())
        self.assertEqual(
            self.calls("xcrun"),
            [["altool", "--upload-package", str(self.ipa), "--api-key", "SAMPLE1", "--api-issuer", "sample"]],
        )
        self.log.write_text("")
        self.assert_refused(self.upload(IOS_ASC_KEY_ID="../key"), "only letters and digits")
        self.assert_refused(self.upload(IOS_ASC_ISSUER_ID=""), "IOS_ASC_ISSUER_ID is empty")
        self.ipa.write_bytes(b"changed")
        self.assertNotEqual(self.upload().returncode, 0)
        self.assertEqual(self.calls("xcrun"), [])


class WorkflowTest(unittest.TestCase):
    """Ruby ships with the macOS runner and reads YAML. Python has no YAML parser in its standard library."""

    @classmethod
    def setUpClass(cls):
        script = "ARGV.each_with_object({}) { |path, all| all[File.basename(path)] = YAML.load_file(path) }.to_json"
        paths = sorted(WORKFLOWS.glob("*.yml"))
        output = subprocess.run(
            ["ruby", "-ryaml", "-rjson", "-e", f"puts {script}", *paths], capture_output=True, check=True
        ).stdout
        cls.workflows = json.loads(output)
        cls.preview = cls.workflows["apple-preview.yml"]
        cls.jobs = cls.preview["jobs"]

    @staticmethod
    def triggers(workflow):
        # YAML 1.1 reads the key "on" as true.
        value = workflow["true"]
        return {value} if isinstance(value, str) else set(value)

    def test_it_runs_only_for_develop_and_by_hand(self):
        self.assertEqual(self.triggers(self.preview), {"push", "workflow_dispatch"})
        self.assertEqual(self.preview["true"]["push"]["branches"], ["develop"])
        self.assertNotIn("tags", self.preview["true"]["push"])
        self.assertEqual(self.preview["permissions"], {})

    def test_pull_request_jobs_hold_no_secret_and_no_environment(self):
        for name, workflow in self.workflows.items():
            self.assertNotIn("pull_request_target", self.triggers(workflow), name)
            if "pull_request" in self.triggers(workflow):
                text = json.dumps(workflow)
                self.assertNotIn("secrets.", text, name)
                self.assertNotIn("secrets[", text, name)
                self.assertFalse([job for job in workflow["jobs"].values() if "environment" in job], name)

    def test_secrets_stay_in_the_approved_signing_jobs(self):
        self.assertNotIn("secrets", json.dumps({**self.preview, "jobs": {}}))
        for name, job in self.jobs.items():
            signing = name in {"ios", "mac"}
            self.assertEqual("secrets." in json.dumps(job), signing, name)
            self.assertEqual(job.get("environment"), "apple-preview" if signing else None, name)
            # A secret on the job would reach the package code that builds the app.
            self.assertNotIn("secrets", json.dumps({**job, "steps": []}), name)
            if signing:
                self.assertEqual(job["permissions"], {"contents": "read"})
                steps = [json.dumps(step) for step in job["steps"]]
                built = next(index for index, step in enumerate(steps) if "ci-build.sh" in step)
                first = next(index for index, step in enumerate(steps) if "secrets." in step)
                self.assertLess(built, first, name)

    def test_every_release_job_needs_develop_an_open_gate_and_approval(self):
        for name, output in (("ios", "release_ios"), ("mac", "release_mac"), ("publish-mac", "release_mac")):
            self.assertEqual(
                self.jobs[name]["if"],
                "github.event_name == 'push' && github.ref == 'refs/heads/develop' "
                f"&& needs.plan.outputs.{output} == 'true'",
            )
        self.assertEqual(self.jobs["publish-mac"]["needs"], ["plan", "mac"])
        writers = [name for name, job in self.jobs.items() if "write" in job["permissions"].values()]
        self.assertEqual(writers, ["publish-mac"])

    def test_only_the_notarized_mac_image_becomes_a_public_artifact(self):
        uploads = [
            (name, step["with"]["path"])
            for name, job in self.jobs.items()
            for step in job["steps"]
            if "upload-artifact" in step.get("uses", "") or "actions/cache" in step.get("uses", "")
        ]
        self.assertEqual(uploads, [("mac", "release/*")])

    def test_runners_are_hosted_and_actions_are_pinned(self):
        for name, job in self.jobs.items():
            self.assertIn(job["runs-on"], {"ubuntu-24.04", "xcode-27"}, name)
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
                if "actions/checkout" in step.get("uses", ""):
                    self.assertIs(step["with"]["persist-credentials"], False)


if __name__ == "__main__":
    unittest.main()
