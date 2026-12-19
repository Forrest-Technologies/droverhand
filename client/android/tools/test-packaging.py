#!/usr/bin/env python3
"""Hold the React Android Play packaging rules in Gradle and the verifier."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GRADLE = (ROOT / "app" / "build.gradle.kts").read_text()
PROPERTIES = (ROOT / "gradle.properties").read_text()
GITIGNORE = (ROOT / ".gitignore").read_text()
VERIFY = Path(__file__).with_name("verify-release.py")


def load_verify():
    spec = importlib.util.spec_from_file_location("verify_release", VERIFY)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PackagingRulesTest(unittest.TestCase):
    def test_debug_keeps_the_dev_application_id(self):
        self.assertIn('val debugApplicationId = "com.forresttechnologies.drover.client.dev"', GRADLE)
        self.assertIn("applicationId = debugApplicationId", GRADLE)

    def test_release_uses_the_approved_play_application_id(self):
        self.assertIn('val releaseApplicationId = "ai.droverhand.client"', GRADLE)
        self.assertIn("variant.applicationId.set(releaseApplicationId)", GRADLE)

    def test_release_forces_live_transport_without_metro_or_sample(self):
        self.assertIn('buildConfigField("boolean", "USE_METRO_DEV_SERVER", "false")', GRADLE)
        self.assertIn('buildConfigField("boolean", "LIVE_TRANSPORT", "true")', GRADLE)
        self.assertIn('buildConfigField("boolean", "FIXTURE_TRANSPORT_ENABLED", "false")', GRADLE)

    def test_version_code_and_name_are_configurable(self):
        self.assertIn('providers.gradleProperty("drover.versionCode")', GRADLE)
        self.assertIn('providers.gradleProperty("drover.versionName")', GRADLE)
        self.assertIn("versionCode = droverVersionCode.get()", GRADLE)
        self.assertIn("versionName = droverVersionName.get()", GRADLE)

    def test_upload_signing_is_opt_in_and_never_falls_back_to_the_debug_key(self):
        self.assertIn('create("upload")', GRADLE)
        self.assertIn("signingConfig = if (uploadSigning != null)", GRADLE)
        self.assertIn("null", GRADLE)
        self.assertNotIn("signingConfigs.getByName(\"debug\")", GRADLE)
        self.assertNotIn("signingConfigs.debug", GRADLE)
        self.assertIn("keystore.properties", GITIGNORE)
        self.assertNotIn("storePassword", PROPERTIES)
        self.assertNotIn("DROVER_UPLOAD", PROPERTIES)

    def test_debug_and_release_build_the_react_native_appmodules_library(self):
        self.assertIn("prefab = true", GRADLE)
        self.assertIn('path = file("src/main/jni/CMakeLists.txt")', GRADLE)
        self.assertIn("libs.versions.ndk.get()", GRADLE)
        cmake = (ROOT / "app" / "src" / "main" / "jni" / "CMakeLists.txt").read_text()
        onload = (ROOT / "app" / "src" / "main" / "jni" / "OnLoad.cpp").read_text()
        self.assertIn("project(appmodules)", cmake)
        self.assertIn("javaModuleProvider", onload)
        self.assertIn("FBReactNativeSpec_ModuleProvider", onload)

    def test_generated_js_assets_use_the_agp_generated_source_api(self):
        self.assertIn("addGeneratedSourceDirectory", GRADLE)
        self.assertIn("BundleAndroidJsTask::outputAssetsDir", GRADLE)
        self.assertIn("PackageAndroidNoticesTask::outputAssetsDir", GRADLE)
        self.assertNotIn("assets.directories.add", GRADLE)
        self.assertNotIn("bundleAndroidFixtureJs", GRADLE)

    def test_release_verifier_requires_packaged_notices(self):
        verify = load_verify()
        self.assertTrue(hasattr(verify, "inspect_notices"))
        self.assertIn("THIRD-PARTY-NOTICES.txt", Path(__file__).with_name("verify-release.py").read_text())

    def test_manifest_parser_reads_unquoted_apk_version_code(self):
        verify = load_verify()
        dump = 'A: http://schemas.android.com/apk/res/android:versionCode(0x0101021b)=1\n'
        self.assertEqual(verify.manifest_attribute(dump, "versionCode"), "1")

    def test_release_build_config_inspector_requires_live_transport(self):
        verify = load_verify()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "BuildConfig.java"
            path.write_text(
                "\n".join(
                    [
                        "public final class BuildConfig {",
                        "  public static final boolean DEBUG = false;",
                        '  public static final String APPLICATION_ID = "ai.droverhand.client";',
                        "  public static final boolean USE_METRO_DEV_SERVER = false;",
                        "  public static final boolean LIVE_TRANSPORT = true;",
                        "  public static final boolean FIXTURE_TRANSPORT_ENABLED = false;",
                        "}",
                    ]
                )
            )
            verify.inspect_build_config(path)

    def test_release_build_config_inspector_rejects_sample_fallback(self):
        verify = load_verify()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "BuildConfig.java"
            path.write_text(
                "\n".join(
                    [
                        "public final class BuildConfig {",
                        "  public static final boolean DEBUG = false;",
                        '  public static final String APPLICATION_ID = "ai.droverhand.client";',
                        "  public static final boolean USE_METRO_DEV_SERVER = false;",
                        "  public static final boolean LIVE_TRANSPORT = false;",
                        "  public static final boolean FIXTURE_TRANSPORT_ENABLED = true;",
                        "}",
                    ]
                )
            )
            with self.assertRaises(SystemExit):
                verify.inspect_build_config(path)


if __name__ == "__main__":
    unittest.main()
