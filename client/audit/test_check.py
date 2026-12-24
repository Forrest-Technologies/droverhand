#!/usr/bin/env python3
"""Negative and positive tests for the PR 1858 npm license audit."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import npm_notices

AUDIT_ROOT = Path(__file__).resolve().parent
REPO = AUDIT_ROOT.parent.parent
CHECK = AUDIT_ROOT / "check.py"


def run_check(repo: Path, extra: list[str] | None = None) -> subprocess.CompletedProcess:
    command = [sys.executable, str(CHECK), "--repo", str(repo), "--audit-root", str(AUDIT_ROOT)]
    if extra:
        command.extend(extra)
    return subprocess.run(command, text=True, capture_output=True)


def copy_repo_slice(target: Path) -> None:
    for relative in (
        "licenses/allowed.json",
        "licenses/allowed-exceptions.json",
        ".github/workflows/security.yml",
        "client/package-lock.json",
        "client/browser/scratch/package-lock.json",
        "client/windows/package-lock.json",
        "client/linux/package-lock.json",
    ):
        source = REPO / relative
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)


class AuditCheckTests(unittest.TestCase):
    def test_clean_checkout_passes_without_claiming_rebuilt_maps(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            result = run_check(repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("This check grants no license approval.", result.stdout)
        self.assertIn("source maps and bundles were not rebuilt", result.stdout)

    def test_native_bundle_in_existing_dist_is_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            bundle = repo / "client/dist/ios.jsbundle"
            bundle.parent.mkdir()
            bundle.write_text("node_modules/jsc-safe-url")
            result = run_check(repo, ["--require-outputs"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ios.jsbundle: node_modules/jsc-safe-url", result.stderr)

    def test_policy_allowlist_edit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            allowed = repo / "licenses/allowed.json"
            data = json.loads(allowed.read_text())
            data.append("CC-BY-4.0")
            allowed.write_text(json.dumps(data) + "\n")
            result = run_check(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("licenses/allowed.json", result.stderr + result.stdout)

    def test_workflow_license_bypasses_fail(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            workflow = repo / ".github/workflows/security.yml"
            workflow.write_text(workflow.read_text() + "\n          license-check: false\n")
            result = run_check(repo)
            self.assertNotEqual(result.returncode, 0)

    def test_notice_texts_and_tampering(self) -> None:
        text = npm_notices.render()
        for name in ("UNICODE LICENSE V3", "Zero-Clause BSD", "Creative Commons Attribution 4.0",
                     "Mathias Bynens", "2017 Robin Frischmann", "2015 Robin Frischmann"):
            self.assertIn(name, text)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "audit"
            shutil.copytree(AUDIT_ROOT, root)
            (root / "evidence/Unicode-3.0.txt").write_text("changed")
            with self.assertRaises(ValueError):
                npm_notices.render(root)

    def test_other_manifest_cannot_inherit_an_exception(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            for path in ("package.json", "yarn.lock", "package-lock.json"):
                manifest = repo / path
                manifest.write_text('{"dependencies":{"alias":"npm:caniuse-lite@1.0.30001835"}}')
                result = run_check(repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("outside its reviewed lockfile", result.stderr)
                manifest.unlink()

    def test_lockfile_integrity_change_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            lock = repo / "client/package-lock.json"
            text = lock.read_text().replace(
                "sha512-IG9v1v4TDMba/t3JZ1D1z1N+t2WIkFg3OnHbYwKR0tgbFbDK86BjYKUF1tPV4AzSESzvrSEDCPHvNs6oL5oyww==",
                "sha512-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==",
            )
            lock.write_text(text)
            result = run_check(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("client/package-lock.json", result.stderr + result.stdout)

    def test_source_map_with_blocked_module_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            source_map = repo / "client/dist/ios.map"
            source_map.parent.mkdir(parents=True)
            source_map.write_text(
                json.dumps(
                    {
                        "version": 3,
                        "sources": [
                            "node_modules/react-native/index.js",
                            "node_modules/caniuse-lite/dist/unpacker/index.js",
                        ],
                    }
                )
            )
            result = run_check(repo, ["--output", str(source_map)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("caniuse-lite", result.stderr + result.stdout)

    def test_bundle_with_generated_unicode_data_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            bundle = repo / "client/dist/browser/app.js"
            bundle.parent.mkdir(parents=True)
            bundle.write_text("const alias = 'Caucasian_Albanian';\n")
            result = run_check(repo, ["--output", str(bundle)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Caucasian_Albanian", result.stderr + result.stdout)

    def test_clean_source_map_passes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            source_map = repo / "clean.map"
            source_map.write_text(
                json.dumps(
                    {
                        "version": 3,
                        "sections": [
                            {
                                "map": {
                                    "sources": [
                                        "node_modules/react/index.js",
                                        "node_modules/react-native/index.js",
                                    ]
                                }
                            }
                        ],
                    }
                )
            )
            result = run_check(repo, ["--output", str(source_map)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no configured markers found in scanned files", result.stdout)

    def test_require_outputs_fails_when_none_exist(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            result = run_check(repo, ["--require-outputs"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--require-outputs", result.stderr + result.stdout)

    def test_require_packages_fails_when_node_modules_absent(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            result = run_check(repo, ["--require-packages"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--require-packages", result.stderr + result.stdout)

    def test_installed_package_hash_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            copy_repo_slice(repo)
            package = repo / "client/node_modules/jsc-safe-url"
            package.mkdir(parents=True)
            (package / "package.json").write_text(
                json.dumps({"name": "jsc-safe-url", "version": "0.2.4", "license": "0BSD"})
            )
            (package / "LICENSE").write_text("not the pinned license\n")
            (package / "README.md").write_text("readme\n")
            (package / "index.js").write_text("exports.toJscSafeUrl = () => {}\n")
            (package / "index.d.ts").write_text("export {}\n")
            result = run_check(repo)
            self.assertNotEqual(result.returncode, 0)

    def test_audit_docs_without_non_approval_fail(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            audit = Path(raw) / "audit"
            shutil.copytree(AUDIT_ROOT, audit, ignore=shutil.ignore_patterns("__pycache__"))
            readme = audit / "README.md"
            readme.write_text(readme.read_text().replace("grants no license approval", "records a review"))
            command = [
                sys.executable,
                str(audit / "check.py"),
                "--repo",
                str(REPO),
                "--audit-root",
                str(audit),
            ]
            result = subprocess.run(command, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("grants no license approval", result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
