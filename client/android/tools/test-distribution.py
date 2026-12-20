#!/usr/bin/env python3
"""Hold the Android package checks offline, with sample artifacts and packages."""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import android_release as release


def load_preflight():
    spec = importlib.util.spec_from_file_location(
        "preflight_distribution", Path(__file__).with_name("preflight-distribution.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ABIS = ("arm64-v8a", "x86")
PREFIXES = {"apk": ("lib/", "assets/"), "aab": ("base/lib/", "base/assets/")}
PACKAGES = [{"key": "node_modules/@sample/package", "name": "@sample/package", "version": "1.0.0",
             "license": "MIT", "licenseText": "Sample license text."}]


class PackageCheckTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        artifact = self.root / "sample.aar"
        self.libraries = {f"{abi}/libsample.so": f"sample {abi}".encode() for abi in ABIS}
        with zipfile.ZipFile(artifact, "w") as archive:
            archive.writestr("META-INF/LICENSE.txt", "Sample artifact license.\n")
            archive.writestr("third_party_licenses.txt", "")
            archive.writestr("META-INF/NOTICE.txt", " \r\n\t")
            for name, data in self.libraries.items():
                archive.writestr(f"jni/{name}", data)
        self.artifacts = {row["coordinate"]: artifact for row in release.load_expected_artifacts()}
        self.app_modules = {f"{abi}/{release.APP_MODULE}": b"local build" for abi in ABIS}
        self.notices = release.render_notices(
            version_name="0.1.0", version_code="1", artifacts=self.artifacts, js_packages=PACKAGES
        )

    def package(self, kind, libraries=None, notices=None):
        library_prefix, asset_prefix = PREFIXES[kind]
        path = self.root / f"app.{kind}"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in (libraries or {**self.libraries, **self.app_modules}).items():
                archive.writestr(library_prefix + name, data)
            archive.writestr(asset_prefix + release.NOTICE_ASSET, self.notices if notices is None else notices)
        return path

    def sbom(self, **changes):
        arguments = {"version_name": "0.1.0", "version_code": "1", "artifacts": self.artifacts,
                     "js_packages": PACKAGES, "notices_sha256": "packaged", **changes}
        return release.render_sbom(**arguments)

    def test_exact_packages_pass_for_both_formats(self):
        self.assertNotIn("third_party_licenses.txt", self.notices)
        self.assertNotIn("META-INF/NOTICE.txt", self.notices)
        for kind in PREFIXES:
            with self.subTest(kind):
                path = self.package(kind)
                modules = release.verify_native_libraries(path, self.artifacts)
                self.assertEqual(set(modules), set(self.app_modules))
                digest = release.verify_packaged_notices(path, self.artifacts)
                self.assertEqual(digest, release.sha256_bytes(self.notices.encode()))

    def test_changed_missing_and_unreviewed_libraries_fail(self):
        complete = {**self.libraries, **self.app_modules}
        cases = {
            "changed": {**complete, "x86/libsample.so": b"other"},
            "missing": {name: data for name, data in complete.items() if name != "x86/libsample.so"},
            "unreviewed": {**complete, "x86/libnew.so": b"new"},
            "no app module": self.libraries,
        }
        for kind in PREFIXES:
            for case, libraries in cases.items():
                with self.subTest(kind, case=case), self.assertRaises(SystemExit):
                    release.verify_native_libraries(self.package(kind, libraries), self.artifacts)

    def test_losing_any_single_notice_fails(self):
        removed = {
            "texts/dtoa-NOTICE.txt": (release.NOTICES / "texts/dtoa-NOTICE.txt").read_text().rstrip(),
            "texts/bolts-1.4.0-PATENTS.txt": (release.NOTICES / "texts/bolts-1.4.0-PATENTS.txt").read_text().rstrip(),
            "META-INF/LICENSE.txt": "Sample artifact license.",
            "IJG acknowledgment": release.IJG_ACKNOWLEDGMENT,
            "Public Suffix List source link": release.PUBLIC_SUFFIX_SOURCE_NOTICE,
            "pending reviews": "okhttp-public-suffix-mpl",
        }
        for name, text in removed.items():
            with self.subTest(name), self.assertRaises(SystemExit) as raised:
                release.verify_packaged_notices(self.package("apk", notices=self.notices.replace(text, "")), self.artifacts)
            self.assertIn(name, str(raised.exception))

    def test_the_sbom_must_describe_this_package_and_inventory(self):
        path = self.root / "sbom.json"
        release.write_json(path, self.sbom())
        release.verify_sbom_inventory(path, self.artifacts, "packaged")
        with self.assertRaises(SystemExit):
            release.verify_sbom_inventory(path, self.artifacts, "other notices")

        stale = self.sbom()
        next(item for item in stale["components"] if item["name"] == "Dragonbox")["licenses"] = []
        release.write_json(path, stale)
        with self.assertRaises(SystemExit):
            release.verify_sbom_inventory(path, self.artifacts, "packaged")

        release.write_json(path, self.sbom(js_packages=[]))
        with self.assertRaises(SystemExit):
            release.verify_sbom_inventory(path, self.artifacts, "packaged")

    def test_the_sbom_records_selections_reviews_and_scoped_names(self):
        components = {item["bom-ref"].split("@")[0]: item for item in self.sbom()["components"]}

        def properties(ref):
            return {(item["name"], item["value"]) for item in components[ref]["properties"]}

        def terms(ref):
            return components[ref]["licenses"][0]["license"]["name"]

        self.assertEqual(terms("pkg:generic/fast_float-rn"), "MIT")
        self.assertIn(("drover:offeredLicenses", "Apache-2.0 OR MIT OR BSL-1.0"), properties("pkg:generic/fast_float-rn"))
        self.assertEqual(terms("pkg:generic/dragonbox"), "Apache-2.0 WITH LLVM-exception")
        self.assertEqual(terms("pkg:generic/lucent-dtoa"), "dtoa")
        self.assertIn(("drover:pendingReview", "bolts-patents-v2"), properties("pkg:generic/bolts-patents"))
        self.assertIn("pkg:npm/%40sample/package", components)
        firebase = dict(properties("pkg:generic/firebase-play-services"))
        self.assertEqual(firebase["drover:pendingReview"], "firebase-play-services-sdk-license")
        self.assertIn("com.google.android.gms:play-services-basement:18.10.0", firebase["drover:mavenArtifacts"])
        self.assertNotIn("drover:embeddedNative", firebase)

    def test_clearing_the_review_file_does_not_open_distribution(self):
        notices = self.root / "notices"
        notices.mkdir()
        (notices / "components.json").write_bytes((release.NOTICES / "components.json").read_bytes())
        (notices / "pending-reviews.json").write_text(json.dumps({"grantsApproval": False, "items": []}))
        with patch.object(release, "NOTICES", notices), self.assertRaises(SystemExit) as raised:
            release.load_reviewed_inventory()
        self.assertIn("bolts-patents-v2", str(raised.exception))
        self.assertIn("firebase-play-services-sdk-license", str(raised.exception))


class PreflightResultTest(unittest.TestCase):
    """Run the real command on packages that pass every other check. Only the reviews can stop it."""

    PACKAGE_CHECKS = {
        "resolve_release_artifacts": {}, "verify_public_suffix": None, "verify_hermes_images": None,
        "verify_native_libraries": {}, "verify_packaged_notices": "digest", "verify_sbom_inventory": None,
        "sha256_file": "digest",
    }

    def run_preflight(self, inventory=None):
        preflight = load_preflight()
        verify = Mock()
        verify.inspect_package.return_value = {"unsigned": "false"}
        replaced = {name: Mock(return_value=value) for name, value in self.PACKAGE_CHECKS.items()}
        replaced["load_verify_release"] = lambda: verify
        if inventory is not None:
            replaced["load_reviewed_inventory"] = lambda: inventory
        with patch.multiple(preflight, **replaced), redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as raised:
            preflight.main(["--apk", "a.apk", "--aab", "a.aab", "--sbom", "s.json",
                            "--version-code", "1", "--version-name", "0.1.0"])
        self.assertNotIn(raised.exception.code, (None, 0))
        return str(raised.exception)

    def test_signed_packages_fail_and_name_every_open_review(self):
        message = self.run_preflight()
        _, pending = release.load_reviewed_inventory()
        self.assertTrue(pending["items"])
        for item in pending["items"]:
            self.assertIn(item["id"], message)

    def test_an_empty_review_list_alone_does_not_authorize_an_upload(self):
        self.assertIn("grants no publication approval", self.run_preflight(([], {"items": []})))


class JavaScriptNoticeTest(unittest.TestCase):
    def load(self, key, license_name, files):
        with tempfile.TemporaryDirectory() as directory:
            client = Path(directory)
            lock = {"packages": {key: {"version": "1.0.0", "license": license_name}}}
            (client / "package-lock.json").write_text(json.dumps(lock))
            (client / "packages.json").write_text(json.dumps({"packages": [key]}))
            for name, text in files.items():
                path = client / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            (client / key).mkdir(parents=True, exist_ok=True)
            with patch.object(release, "CLIENT_ROOT", client):
                return release.load_js_packages(client / "packages.json")

    def test_a_package_never_borrows_the_react_native_license(self):
        react_native = {"node_modules/react-native/LICENSE": "Meta copyright"}
        with self.assertRaises(SystemExit):
            self.load("node_modules/other", "MIT", react_native)
        own = self.load("node_modules/other", "MIT", {**react_native, "node_modules/other/LICENSE": "Own copyright"})
        self.assertEqual(own[0]["licenseText"], "Own copyright")

    def test_terms_outside_the_allowlist_fail(self):
        with self.assertRaises(SystemExit):
            self.load("node_modules/other", "MPL-2.0", {"node_modules/other/LICENSE": "MPL"})


if __name__ == "__main__":
    unittest.main()
