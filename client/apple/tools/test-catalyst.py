#!/usr/bin/env python3
"""Hold the Mac Catalyst packaging rules without signing, notarizing, or launching."""
from __future__ import annotations

import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catalyst_release import (
    ARCHIVE_NAME,
    CATALYST_SLICE,
    ENTITLEMENTS_NAME,
    FIXTURES,
    FORBIDDEN_ENTITLEMENTS,
    HANDOFF_NAME,
    MAC_IDENTITY,
    MAC_SECRETS,
    SIGNING_ORDER,
    dmg_name,
    handoff_document,
    inspect_layout,
    parse_macos_version,
    parse_vtool_platform,
    planned_entitlements,
    signing_entitlements,
    write_entitlements,
    write_handoff,
    write_info_plist,
)


APPLE = Path(__file__).resolve().parents[1]
CLIENT = APPLE.parent
REPO = CLIENT.parent
TOOLS = APPLE / "tools"
BUILD = (TOOLS / "build.sh").read_text()
PACKAGE = (TOOLS / "package-catalyst.sh").read_text()
SIGN = (TOOLS / "sign-catalyst.sh").read_text()
VERIFY = (TOOLS / "verify-catalyst.py").read_text()
PREFLIGHT = (TOOLS / "preflight-catalyst.py").read_text()
CHECK = (TOOLS / "check-catalyst.sh").read_text()
DESKTOP = (REPO / "scripts" / "package-desktop-macos.sh").read_text()
RELEASE = (REPO / ".github" / "workflows" / "release.yml").read_text()
DEV_PLIST = (APPLE / "Info.plist").read_text()
PROD_PLIST = (APPLE / "Info.production.plist").read_text()
PENDING = json.loads((APPLE / "notices" / "pending-reviews.json").read_text())
SIGNING_ENV = (
    "MACOS_CERTIFICATE_BASE64",
    "MACOS_CERTIFICATE_PASSWORD",
    "APPLE_NOTARY_KEY_BASE64",
    "APPLE_NOTARY_KEY_ID",
    "APPLE_NOTARY_ISSUER_ID",
)


class CatalystPackagingRulesTest(unittest.TestCase):
    def test_default_mac_and_catalyst_development_paths_stay_unchanged(self):
        self.assertIn("<string>ai.droverhand.client.dev</string>", DEV_PLIST)
        self.assertIn("maccatalyst-arm64", BUILD)
        self.assertIn("DroverHand Dev.app", BUILD)
        self.assertIn('"$apple_root/Info.plist"', BUILD)
        self.assertNotIn("package-catalyst", BUILD)
        self.assertNotIn("com.forresttechnologies.drover.client", BUILD)
        self.assertIn("com.forresttechnologies.drover.client", DESKTOP)
        self.assertIn("Drover.Native", DESKTOP)
        self.assertIn("com.apple.security.cs.allow-jit", DESKTOP)
        self.assertIn("scripts/package-desktop-macos.sh", RELEASE)
        self.assertNotIn("package-catalyst", RELEASE)
        self.assertNotIn("sign-catalyst", RELEASE)

    def test_ios_production_identity_is_not_the_mac_candidate(self):
        self.assertIn("<string>ai.droverhand.client</string>", PROD_PLIST)
        self.assertNotIn(MAC_IDENTITY, PROD_PLIST)
        self.assertIn(MAC_IDENTITY, PACKAGE)
        self.assertNotIn("ai.droverhand.client.dev", PACKAGE)

    def test_packaging_is_opt_in_unsigned_and_refuses_secrets(self):
        self.assertIn("package-catalyst.sh <output-dir> <version>", PACKAGE)
        self.assertIn("--require-unsigned", PACKAGE)
        self.assertIn("index.apple.js --apple-host", PACKAGE)
        self.assertIn("This candidate stays unsigned", PACKAGE)
        self.assertIn("Catalyst packaging refuses signing secrets", PACKAGE)
        self.assertNotIn("codesign --force", PACKAGE)
        self.assertNotIn("notarytool", PACKAGE)
        self.assertNotIn("stapler", PACKAGE)
        for name in SIGNING_ENV:
            self.assertIn(name, PACKAGE)
        self.assertIn("hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework", PACKAGE)
        self.assertNotIn("sdk/local/hermesvm.xcframework", PACKAGE)
        self.assertIn(CATALYST_SLICE, PACKAGE)
        self.assertNotIn("ditto \"$sdk\"", PACKAGE)

    def test_bundle_layout_matches_a_mac_app(self):
        for fragment in (
            "Contents/MacOS",
            "Contents/Frameworks",
            "Contents/Resources",
            "@executable_path/../Frameworks",
            "DroverHand.icns",
            "PrivacyInfo.xcprivacy",
        ):
            self.assertIn(fragment, PACKAGE)
        self.assertNotIn("Drover.Native", PACKAGE)
        self.assertNotIn("libhostfxr", PACKAGE)

    def test_version_form_matches_the_current_mac_packager(self):
        parsed = parse_macos_version("1.2.3")
        self.assertEqual(parsed["shortVersion"], "1.2.3")
        self.assertEqual(parsed["bundleVersion"], "1.2.399999")
        preview = parse_macos_version("1.2.3-preview.1")
        self.assertEqual(preview["shortVersion"], "1.2.3")
        self.assertEqual(preview["bundleVersion"], "1.2.300001")
        with self.assertRaises(SystemExit):
            parse_macos_version("dev")
        with self.assertRaises(SystemExit):
            parse_macos_version("1.2.3-preview.99999")
        self.assertEqual(dmg_name("0.1.0"), "drover-macos-arm64-0.1.0-unsigned.dmg")
        self.assertIn("1.2.3-preview.1", DESKTOP)

    def test_entitlements_keep_microphone_and_keychain_without_jit(self):
        planned = planned_entitlements()
        self.assertIs(planned["com.apple.security.device.audio-input"], True)
        self.assertEqual(
            planned["keychain-access-groups"],
            [f"$(AppIdentifierPrefix){MAC_IDENTITY}"],
        )
        for key in FORBIDDEN_ENTITLEMENTS:
            self.assertNotIn(key, planned)
        dotnet = plistlib.loads((FIXTURES / "dotnet-macos-entitlements.plist").read_bytes())
        self.assertIn("com.apple.security.cs.allow-jit", dotnet)
        self.assertNotEqual(planned, dotnet)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ENTITLEMENTS_NAME
            write_entitlements(path)
            self.assertEqual(plistlib.loads(path.read_bytes()), planned)

    def test_signing_resolves_only_a_concrete_app_prefix(self):
        for invalid in ("", "$(AppIdentifierPrefix)", "0123456789.", "012345678*"):
            with self.assertRaises(ValueError):
                signing_entitlements(invalid)
        signed = signing_entitlements("0123456789")
        self.assertEqual(signed["keychain-access-groups"], [f"0123456789.{MAC_IDENTITY}"])
        self.assertTrue(signed["com.apple.security.device.audio-input"])
        self.assertNotIn("com.apple.security.cs.allow-jit", signed)

    def test_hardened_signing_order_is_inside_out(self):
        self.assertEqual(
            SIGNING_ORDER,
            (
                "nested-framework-macho",
                "framework-bundles",
                "main-executable",
                "app-bundle",
                "disk-image",
            ),
        )
        nested = SIGN.index("nested_macho_files")
        frameworks = SIGN.index('for framework in "$frameworks"/*.framework')
        executable = SIGN.index('"$executable"')
        bundle = SIGN.index('codesign "${sign[@]}" --entitlements "$entitlements" "$app"')
        self.assertLess(nested, frameworks)
        self.assertLess(frameworks, executable)
        self.assertLess(executable, bundle)
        self.assertIn("--options runtime", SIGN)
        self.assertIn("--timestamp", SIGN)
        self.assertIn("allow-jit", SIGN)
        self.assertNotIn("notarytool", SIGN)
        self.assertNotIn("package-catalyst.sh", SIGN)
        self.assertNotIn("sign-catalyst.sh", PACKAGE)

    def test_handoff_preserves_the_protected_dmg_contract(self):
        document = handoff_document("0.1.0")
        self.assertIs(document["optIn"], True)
        self.assertEqual(document["defaultPipeline"], "dotnet-desktop-dmg")
        self.assertEqual(document["identity"], MAC_IDENTITY)
        self.assertIs(document["allowJit"], False)
        self.assertIs(document["hardenedRuntime"], True)
        self.assertEqual(document["dmg"], "drover-macos-arm64-0.1.0-unsigned.dmg")
        self.assertEqual(document["archive"], ARCHIVE_NAME)
        self.assertEqual(document["preserves"]["secrets"], list(MAC_SECRETS))
        self.assertIn("scripts/package-desktop-macos.sh", document["forbidden"])
        self.assertIn("com.apple.security.cs.allow-jit", document["forbidden"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / HANDOFF_NAME
            write_handoff(path, "0.1.0")
            loaded = json.loads(path.read_text())
        self.assertEqual(loaded["identity"], MAC_IDENTITY)

    def test_info_plist_rewrites_the_production_template_to_the_mac_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Info.plist"
            parsed = write_info_plist(path, "0.1.0-preview.2")
            info = plistlib.loads(path.read_bytes())
        self.assertEqual(info["CFBundleIdentifier"], MAC_IDENTITY)
        self.assertEqual(info["CFBundleExecutable"], "DroverHand")
        self.assertEqual(info["CFBundleShortVersionString"], "0.1.0")
        self.assertEqual(info["CFBundleVersion"], parsed["bundleVersion"])
        self.assertEqual(info["CFBundleSupportedPlatforms"], ["MacOSX"])
        self.assertIs(info["LSRequiresIPhoneOS"], False)
        self.assertEqual(info["LSMinimumSystemVersion"], "14.0")
        self.assertNotEqual(info["CFBundleIdentifier"], "ai.droverhand.client")

    def test_ios_layout_fixture_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "DroverHand.app"
            app.mkdir()
            (app / "Info.plist").write_bytes((FIXTURES / "ios-layout-Info.plist").read_bytes())
            with self.assertRaises(SystemExit) as raised:
                inspect_layout(app)
        self.assertIn("Mac Contents bundle", str(raised.exception))

    def test_vtool_fixtures_distinguish_catalyst_from_ios(self):
        catalyst = parse_vtool_platform((FIXTURES / "vtool-maccatalyst.txt").read_text())
        ios = parse_vtool_platform((FIXTURES / "vtool-ios.txt").read_text())
        self.assertEqual(catalyst, "MACCATALYST")
        self.assertEqual(ios, "IOS")
        helpers = (TOOLS / "catalyst_release.py").read_text()
        self.assertIn("MACCATALYST", helpers)
        self.assertIn("missing the arm64 slice", helpers)
        self.assertIn("require_catalyst_macho", VERIFY)

    def test_notices_and_preflight_fail_closed(self):
        notices = (TOOLS / "package-catalyst-notices.py").read_text()
        helpers = (TOOLS / "catalyst_release.py").read_text()
        self.assertIn(MAC_IDENTITY, helpers)
        self.assertIn("Pending maintainer reviews", helpers)
        self.assertIn("Pinned Hermes license is missing", helpers)
        self.assertIn("load_js_packages", helpers)
        self.assertIn('app / "Contents" / "Resources"', helpers)
        self.assertIs(PENDING["grantsApproval"], False)
        self.assertGreaterEqual(len(PENDING["items"]), 1)
        self.assertIn("failed closed", PREFLIGHT)
        self.assertIn("pending_reviews()", PREFLIGHT)
        self.assertIn("allow-jit", PREFLIGHT)
        self.assertNotIn("licenses/allowed.json", PACKAGE)

    def test_verifier_requires_mac_identity_slices_and_notices(self):
        self.assertIn("MAC_IDENTITY", VERIFY)
        self.assertIn("require_catalyst_macho", VERIFY)
        self.assertIn("notices", VERIFY)
        self.assertIn("THIRD-PARTY-NOTICES.txt", (APPLE / "CATALYST.md").read_text())
        self.assertIn("must not carry the current .NET Mac payload", VERIFY)
        self.assertIn("--require-unsigned", VERIFY)
        self.assertIn("ENTITLEMENTS_NAME", VERIFY)

    def test_check_script_builds_at_most_one_candidate(self):
        self.assertIn("test-catalyst.py", CHECK)
        self.assertIn("package-catalyst.sh", CHECK)
        self.assertEqual(CHECK.count("package-catalyst.sh"), 1)
        self.assertIn("skipped the unsigned build", CHECK)
        self.assertNotIn("sign-catalyst.sh", CHECK)
        self.assertNotIn("iossimulator", CHECK)
        self.assertNotIn("ios-arm64", CHECK)

    def test_icon_source_is_the_mac_brand_kit(self):
        icon = REPO / "assets/brandkit/03-platforms/macos/DroverHand.icns"
        self.assertTrue(icon.is_file())
        self.assertIn("assets/brandkit/03-platforms/macos/DroverHand.icns", PACKAGE)

    def test_missing_catalyst_slices_fail_closed(self):
        from catalyst_release import require_catalyst_slices

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(SystemExit) as raised:
                require_catalyst_slices(Path(directory))
        self.assertIn("Missing Catalyst framework slice", str(raised.exception))

    def test_missing_notice_inputs_fail_closed(self):
        from apple_release import load_js_packages

        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "js-packages.json"
            with self.assertRaises((SystemExit, FileNotFoundError, json.JSONDecodeError)):
                load_js_packages(missing)
            empty = Path(directory) / "empty.json"
            empty.write_text(json.dumps({"packages": []}))
            with self.assertRaises(SystemExit):
                load_js_packages(empty)

    def test_catalyst_docs_record_the_parent_interface(self):
        docs = (APPLE / "CATALYST.md").read_text()
        self.assertIn("catalyst-handoff.json", docs)
        self.assertIn("catalyst-app.tar.gz", docs)
        self.assertIn("scripts/package-desktop-macos.sh", docs)
        self.assertIn("sign-catalyst.sh", docs)
        self.assertIn(MAC_IDENTITY, docs)
        self.assertIn("allow-jit", docs)
        self.assertIn("does not edit `release.yml`", docs)


if __name__ == "__main__":
    unittest.main()
