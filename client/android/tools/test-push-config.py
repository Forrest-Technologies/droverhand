#!/usr/bin/env python3
"""Hold the opt-in, fail-closed Android release push configuration."""
from __future__ import annotations

import contextlib
import io
import secrets
import string
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import android_push_config as push
from android_push_config import PushConfigError, resolve_push_config

ROOT = Path(__file__).resolve().parents[1]
ALPHABET = string.ascii_letters + string.digits + "_-"


def make_values() -> dict[str, str]:
    """A fresh, syntactically valid set. Nothing here is a real credential."""
    sender = "".join(secrets.choice(string.digits) for _ in range(12))
    return {
        "expoProjectId": str(uuid.uuid4()),
        "firebaseAppId": f"1:{sender}:android:{secrets.token_hex(8)}",
        "firebaseApiKey": "AIza" + "".join(secrets.choice(ALPHABET) for _ in range(35)),
        "firebaseProjectId": "drover-" + secrets.token_hex(3),
        "firebaseSenderId": sender,
    }


def as_environ(values: dict[str, str]) -> dict[str, str]:
    return {push.FIELDS[key][0]: value for key, value in values.items()}


def as_build_config(values: dict[str, str]) -> dict[str, str]:
    names = {
        "expoProjectId": "PUSH_EXPO_PROJECT_ID",
        "firebaseAppId": "PUSH_FIREBASE_APP_ID",
        "firebaseApiKey": "PUSH_FIREBASE_API_KEY",
        "firebaseProjectId": "PUSH_FIREBASE_PROJECT_ID",
        "firebaseSenderId": "PUSH_FIREBASE_SENDER_ID",
    }
    return {names[key]: value for key, value in values.items()}


class ResolvePushConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.properties = Path(self.directory.name) / "push.properties"

    def resolve(self, environ: dict[str, str] | None = None):
        return resolve_push_config(properties=self.properties, environ=environ or {})

    def write(self, values: dict[str, str]) -> None:
        self.properties.write_text("\n".join(f"{key}={value}" for key, value in values.items()) + "\n")

    def test_no_input_stays_unconfigured(self):
        config = self.resolve()
        self.assertFalse(config.configured)
        self.assertEqual(config.gradle_values()["expoProjectId"], "")

    def test_a_complete_environment_configures_push(self):
        values = make_values()
        config = self.resolve(as_environ(values))
        self.assertTrue(config.configured)
        self.assertEqual(config.gradle_values(), values)

    def test_a_complete_properties_file_configures_push(self):
        values = make_values()
        self.write(values)
        self.assertEqual(self.resolve().gradle_values(), values)

    def test_environment_and_file_may_split_the_set(self):
        values = make_values()
        self.write({"expoProjectId": values["expoProjectId"]})
        rest = {key: value for key, value in values.items() if key != "expoProjectId"}
        self.assertEqual(self.resolve(as_environ(rest)).gradle_values(), values)

    def test_environment_and_file_must_agree(self):
        values = make_values()
        self.write(values)
        other = dict(values, expoProjectId=str(uuid.uuid4()))
        with self.assertRaisesRegex(PushConfigError, "disagree"):
            self.resolve(as_environ(other))

    def test_every_partial_set_fails_the_build(self):
        values = make_values()
        for missing in values:
            with self.subTest(missing=missing):
                partial = {key: value for key, value in values.items() if key != missing}
                with self.assertRaisesRegex(PushConfigError, "Supply all five values, or none"):
                    self.resolve(as_environ(partial))

    def test_a_single_value_is_partial(self):
        with self.assertRaisesRegex(PushConfigError, "Supply all five values, or none"):
            self.resolve({push.FIELDS["expoProjectId"][0]: str(uuid.uuid4())})

    def test_blank_values_count_as_absent(self):
        blank = {push.FIELDS[key][0]: "   " for key in push.FIELDS}
        self.assertFalse(self.resolve(blank).configured)

    def test_every_malformed_field_fails_the_build(self):
        broken = {
            "expoProjectId": "not-a-uuid",
            "firebaseAppId": "1:123:android:zz",
            "firebaseApiKey": "short",
            "firebaseProjectId": "Bad_Project",
            "firebaseSenderId": "12ab",
        }
        for key, value in broken.items():
            with self.subTest(field=key):
                values = make_values()
                values[key] = value
                with self.assertRaises(PushConfigError):
                    self.resolve(as_environ(values))

    def test_error_messages_never_repeat_a_value(self):
        values = make_values()
        values["firebaseApiKey"] = "AIza" + "!" * 35
        with self.assertRaises(PushConfigError) as caught:
            self.resolve(as_environ(values))
        self.assertNotIn(values["firebaseApiKey"], str(caught.exception))
        self.assertNotIn(values["expoProjectId"], str(caught.exception))

    def test_app_id_and_sender_id_must_name_one_project(self):
        values = make_values()
        values["firebaseSenderId"] = "9" * 12
        with self.assertRaisesRegex(PushConfigError, "different projects"):
            self.resolve(as_environ(values))

    def test_a_credential_shaped_value_is_refused(self):
        values = make_values()
        values["expoProjectId"] = "ExponentPushToken[abc]"
        with self.assertRaisesRegex(PushConfigError, "credential"):
            self.resolve(as_environ(values))

    def test_a_misspelled_setting_fails_instead_of_being_ignored(self):
        with self.assertRaisesRegex(PushConfigError, "not a push setting"):
            self.resolve({f"{push.ENV_PREFIX}FIREBASE_APPID": "x"})

    def test_unknown_and_repeated_property_keys_fail(self):
        self.properties.write_text("serviceAccount=x\n")
        with self.assertRaisesRegex(PushConfigError, "unknown key"):
            self.resolve()
        self.properties.write_text("expoProjectId=a\nexpoProjectId=b\n")
        with self.assertRaisesRegex(PushConfigError, "repeats"):
            self.resolve()
        self.properties.write_text("no equals sign\n")
        with self.assertRaisesRegex(PushConfigError, "key=value"):
            self.resolve()

    def test_comments_and_blank_lines_are_ignored(self):
        values = make_values()
        self.properties.write_text(
            "# publisher values, never committed\n\n"
            + "\n".join(f"{key} = {value}" for key, value in values.items())
            + "\n"
        )
        self.assertEqual(self.resolve().gradle_values(), values)

    def test_report_never_prints_a_value(self):
        values = make_values()
        text = push.report(self.resolve(as_environ(values)))
        for value in values.values():
            self.assertNotIn(value, text)
        self.assertIn("pushConfigured=true", text)
        self.assertIn("pushConfigured=false", push.report(push.UNCONFIGURED))


class MainTest(unittest.TestCase):
    def run_main(self, environ: dict[str, str], argv: list[str]):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "push.properties"
            with (
                mock.patch.object(push, "properties_path", return_value=missing),
                mock.patch.dict(push.os.environ, environ, clear=True),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = push.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_gradle_output_for_an_unconfigured_build(self):
        code, out, err = self.run_main({}, ["--gradle"])
        self.assertEqual((code, out.strip(), err), (0, "configured=false", ""))

    def test_gradle_output_for_a_configured_build(self):
        values = make_values()
        code, out, _ = self.run_main(as_environ(values), ["--gradle"])
        self.assertEqual(code, 0)
        lines = dict(line.split("=", 1) for line in out.strip().splitlines())
        self.assertEqual(lines.pop("configured"), "true")
        self.assertEqual(lines, values)

    def test_require_configured_refuses_an_unconfigured_build(self):
        code, out, err = self.run_main({}, ["--require-configured"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("required", err)

    def test_require_configured_accepts_a_complete_set_without_printing_values(self):
        values = make_values()
        code, out, _ = self.run_main(as_environ(values), ["--require-configured"])
        self.assertEqual(code, 0)
        for value in values.values():
            self.assertNotIn(value, out)

    def test_a_partial_set_exits_nonzero_with_a_clear_message(self):
        code, out, err = self.run_main({push.FIELDS["expoProjectId"][0]: str(uuid.uuid4())}, ["--gradle"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Supply all five values, or none", err)


class ReleaseBuildConfigTest(unittest.TestCase):
    def test_an_unconfigured_release_is_fine(self):
        empty = {name: "" for name in as_build_config(make_values())}
        self.assertIsNone(push.release_build_config_problem(empty))

    def test_a_complete_release_is_fine(self):
        self.assertIsNone(push.release_build_config_problem(as_build_config(make_values())))

    def test_a_partial_release_is_refused(self):
        fields = as_build_config(make_values())
        fields["PUSH_FIREBASE_API_KEY"] = ""
        self.assertIn("partial", push.release_build_config_problem(fields))

    def test_a_malformed_release_is_refused(self):
        fields = as_build_config(make_values())
        fields["PUSH_EXPO_PROJECT_ID"] = "nope"
        self.assertIn("invalid", push.release_build_config_problem(fields))

    def test_a_mismatched_release_is_refused(self):
        fields = as_build_config(make_values())
        fields["PUSH_FIREBASE_SENDER_ID"] = "9" * 12
        self.assertIn("different Firebase projects", push.release_build_config_problem(fields))

    def test_a_missing_field_is_refused(self):
        fields = as_build_config(make_values())
        del fields["PUSH_FIREBASE_APP_ID"]
        self.assertIn("every PUSH_ field", push.release_build_config_problem(fields))


class VerifyReleaseTest(unittest.TestCase):
    @staticmethod
    def load_verify():
        import importlib.util

        path = Path(__file__).with_name("verify-release.py")
        spec = importlib.util.spec_from_file_location("verify_release", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    def inspect(self, fields: dict[str, str]):
        verify = self.load_verify()
        lines = ["public final class BuildConfig {"]
        lines += [f'  public static final String {name} = "{value}";' for name, value in fields.items()]
        lines.append("}")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "BuildConfig.java"
            path.write_text(chr(10).join(lines))
            return verify.inspect_push_build_config(path)

    def test_an_unconfigured_release_passes_and_reports_unconfigured(self):
        self.assertFalse(self.inspect({name: "" for name in as_build_config(make_values())}))

    def test_a_configured_release_passes_and_reports_configured(self):
        self.assertTrue(self.inspect(as_build_config(make_values())))

    def test_a_partial_release_fails(self):
        fields = as_build_config(make_values())
        fields["PUSH_FIREBASE_PROJECT_ID"] = ""
        with self.assertRaises(SystemExit):
            self.inspect(fields)

    def test_a_release_without_the_fields_fails(self):
        with self.assertRaises(SystemExit):
            self.inspect({})


class RepositoryRulesTest(unittest.TestCase):
    def test_the_properties_file_is_gitignored(self):
        self.assertIn("push.properties", (ROOT / ".gitignore").read_text().splitlines())

    def test_no_google_services_file_is_in_the_tree(self):
        self.assertEqual(list(ROOT.rglob("google-services.json")), [])

    def test_gradle_does_not_apply_the_google_services_plugin(self):
        gradle = (ROOT / "app" / "build.gradle.kts").read_text()
        self.assertNotIn("com.google.gms", gradle)
        self.assertNotIn("google-services", gradle)

    def test_gradle_runs_the_tool_only_when_input_is_supplied(self):
        gradle = (ROOT / "app" / "build.gradle.kts").read_text()
        self.assertIn("tools/android_push_config.py", gradle)
        self.assertIn("DROVER_ANDROID_PUSH_", gradle)
        self.assertIn('rootProject.file("push.properties")', gradle)

    def test_only_the_release_build_type_receives_push_values(self):
        gradle = (ROOT / "app" / "build.gradle.kts").read_text()
        release = gradle[gradle.index("        release {") : gradle.index("    compileOptions")]
        self.assertIn("releasePushConfig?.let", release)
        self.assertIn('buildConfigField("String", name,', release)
        debug = gradle[gradle.index("        debug {") : gradle.index("        release {")]
        self.assertNotIn("PUSH_", debug)
        self.assertNotIn("releasePushConfig", debug)
        defaults = gradle[gradle.index("defaultConfig {") : gradle.index("    buildFeatures")]
        self.assertIn("pushConfigFields.forEach", defaults)
        for name in as_build_config(make_values()):
            self.assertIn(f'"{name}"', gradle)

    def test_manifest_keeps_launch_from_registering_or_prompting(self):
        manifest = (ROOT / "app" / "src" / "main" / "AndroidManifest.xml").read_text()
        self.assertIn('android:name="firebase_messaging_auto_init_enabled"', manifest)
        self.assertIn('android:name="firebase_analytics_collection_enabled"', manifest)
        self.assertIn("com.google.firebase.provider.FirebaseInitProvider", manifest)
        self.assertIn('tools:node="remove"', manifest)
        self.assertIn("android.permission.POST_NOTIFICATIONS", manifest)


if __name__ == "__main__":
    unittest.main()
