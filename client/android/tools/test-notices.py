#!/usr/bin/env python3
"""Hold notice packaging, SBOM generation, and fail-closed distribution preflight."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from android_release import (
    NOTICE_ASSET,
    NOTICES,
    load_js_packages,
    notices_required_markers,
    read_json,
    render_notices,
    render_sbom,
    resolve_release_artifacts,
    sha256_bytes,
    verify_vendored_texts,
    verify_hermes_images,
    verify_public_suffix,
)


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {
    "packages": [
        "node_modules/react",
        "node_modules/react-native",
        "node_modules/scheduler",
    ]
}


class PublicSuffixTest(unittest.TestCase):
    def test_resource_and_notice_must_match_reviewed_pair(self):
        pins = {"okhttp492": {"publicsuffixesGzSha256": sha256_bytes(b"list"), "noticeSha256": sha256_bytes(b"terms")}}
        with tempfile.TemporaryDirectory() as directory, patch("android_release.read_json", return_value=pins):
            for suffix, prefix in [("apk", ""), ("aab", "base/root/")]:
                path = Path(directory) / f"app.{suffix}"
                for data, notice in [(b"list", b"terms"), (None, b"terms"), (b"new", b"terms"), (b"list", b"new"), (b"list", None)]:
                    with zipfile.ZipFile(path, "w") as archive:
                        for name, content in [("publicsuffixes.gz", data), ("NOTICE", notice)]:
                            if content is not None:
                                archive.writestr(f"{prefix}okhttp3/internal/publicsuffix/{name}", content)
                    if (data, notice) == (b"list", b"terms"):
                        verify_public_suffix(path)
                    else:
                        with self.assertRaises(SystemExit):
                            verify_public_suffix(path)


class HermesImagesTest(unittest.TestCase):
    def test_only_audited_images_pass(self):
        pins = {"releaseNative": {"arm64-v8a": {"strippedSha256": sha256_bytes(b"pinned")}}}
        with tempfile.TemporaryDirectory() as directory, patch("android_release.read_json", return_value=pins):
            for suffix, prefix in [("apk", "lib"), ("aab", "base/lib")]:
                path = Path(directory) / f"app.{suffix}"
                name = f"{prefix}/arm64-v8a/libhermesvm.so"
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(name, b"pinned")
                verify_hermes_images(path)
                for files in [{}, {name: b"changed"}, {name: b"pinned", "other/libhermesvm.so": b"extra"}]:
                    with zipfile.ZipFile(path, "w") as archive:
                        for entry, content in files.items():
                            archive.writestr(entry, content)
                    with self.assertRaises(SystemExit):
                        verify_hermes_images(path)


class NoticePackagingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            packages_file = Path(directory) / "packages.json"
            packages_file.write_text(json.dumps(PACKAGES))
            try:
                cls.artifacts = resolve_release_artifacts()
                cls.js_packages = load_js_packages(packages_file)
            except SystemExit as missing:
                # SystemExit would end the whole run and hide the offline results.
                raise RuntimeError(f"Resolve Gradle and npm first: {missing}") from missing

    def test_vendored_texts_match_the_manifest(self):
        verified = verify_vendored_texts()
        self.assertGreaterEqual(len(verified), 30)
        manifest = read_json(NOTICES / "manifest.json")
        self.assertIs(manifest["grantsApproval"], False)

    def test_pending_reviews_grant_no_approval(self):
        pending = read_json(NOTICES / "pending-reviews.json")
        self.assertIs(pending["grantsApproval"], False)
        self.assertGreaterEqual(len(pending["items"]), 1)
        ids = [item["id"] for item in pending["items"]]
        self.assertIn("bolts-patents-v2", ids)
        self.assertIn("okhttp-public-suffix-mpl", ids)
        self.assertIn("firebase-play-services-sdk-license", ids)

    def test_notices_are_reproducible_and_contain_actual_texts(self):
        first = render_notices(
            version_name="0.1.0",
            version_code="1",
            artifacts=self.artifacts,
            js_packages=self.js_packages,
        )
        second = render_notices(
            version_name="0.1.0",
            version_code="1",
            artifacts=self.artifacts,
            js_packages=self.js_packages,
        )
        self.assertEqual(first, second)
        for marker in notices_required_markers():
            self.assertIn(marker, first)
        self.assertIn("BSD License", first)
        self.assertIn("Permission is hereby granted, free of charge", first)
        self.assertIn("Version: 0.1.0 (1)", first)
        self.assertIn("This file grants no license approval", first)

    def test_sbom_is_reproducible_and_unapproved(self):
        notices = render_notices(
            version_name="0.1.0",
            version_code="1",
            artifacts=self.artifacts,
            js_packages=self.js_packages,
        )
        digest = sha256_bytes(notices.encode("utf-8"))
        first = render_sbom(
            version_name="0.1.0",
            version_code="1",
            artifacts=self.artifacts,
            js_packages=self.js_packages,
            notices_sha256=digest,
        )
        second = render_sbom(
            version_name="0.1.0",
            version_code="1",
            artifacts=self.artifacts,
            js_packages=self.js_packages,
            notices_sha256=digest,
        )
        self.assertEqual(first, second)
        self.assertEqual(first["bomFormat"], "CycloneDX")
        properties = {item["name"]: item["value"] for item in first["metadata"]["properties"]}
        self.assertEqual(properties["drover:distributionApproved"], "false")
        self.assertEqual(properties["drover:noticesSha256"], digest)
        names = {item["name"] for item in first["components"]}
        self.assertIn("react-android", names)
        self.assertIn("hermes-android", names)
        self.assertIn("okhttp", names)
        self.assertIn("bolts-tasks", names)
        self.assertTrue({"LLVH ConvertUTF", "LLVH regular expressions", "LLVH MD5"} <= names)
        jpeg = next(item for item in first["components"] if item["name"] == "libjpeg-turbo")
        self.assertEqual(jpeg["licenses"][0]["license"]["name"], "IJG AND BSD-3-Clause AND Zlib")

    def test_preflight_fails_closed_while_reviews_remain(self):
        pending = read_json(NOTICES / "pending-reviews.json")
        self.assertTrue(pending["items"])
        script = (ROOT / "tools" / "preflight-distribution.py").read_text()
        self.assertIn("failed closed", script)
        self.assertIn("grants no waiver", script)


class GradleNoticeWiringTest(unittest.TestCase):
    def test_release_and_debug_package_notices(self):
        gradle = (ROOT / "app" / "build.gradle.kts").read_text()
        self.assertIn("PackageAndroidNoticesTask", gradle)
        self.assertIn("package${variantName}AndroidNotices", gradle)
        self.assertIn("--packages-out", gradle)
        self.assertIn("preflightAndroidDistribution", gradle)
        self.assertIn("outputs/sbom/drover-android-", gradle)

    def test_unsigned_release_stays_unsigned(self):
        gradle = (ROOT / "app" / "build.gradle.kts").read_text()
        self.assertIn("signingConfig = if (uploadSigning != null)", gradle)
        self.assertNotIn("signingConfigs.debug", gradle)


if __name__ == "__main__":
    unittest.main()
