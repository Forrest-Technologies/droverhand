#!/usr/bin/env python3
"""Reproduce the PR 1858 npm license-blocker audit.

Reads lockfiles, policy files, vendored license texts, optional installed
packages, and optional generated bundles or source maps. Does not install
packages, rebuild Metro, change policy, or grant a license approval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

AUDIT_ROOT = Path(__file__).resolve().parent
DEFAULT_REPO = AUDIT_ROOT.parent.parent
PINS = json.loads((AUDIT_ROOT / "pins.json").read_text())
BLOCKED_LICENSE_IDS = ("CC-BY-4.0", "Unicode", "LicenseRef-scancode-unicode")
NAME_CLEARANCES = ("caniuse-lite", "css-in-js-utils", "inline-style-prefixer",
                   "unicode-match-property-value-ecmascript")
# Audited in backend/checks/licenses.py (aiohappyeyeballs is PSF-2.0; certifi and pathspec are dev-only MPL-2.0,
# refused in serving images by backend/checks/licenses.py).
PYPI_CLEARANCES = ("aiohappyeyeballs", "certifi", "pathspec")
NON_APPROVAL = "grants no license approval"
OUTPUT_SUFFIXES = {".js", ".map", ".json", ".bundle", ".jsbundle", ".txt"}


def fail(message: str) -> None:
    raise SystemExit(message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> object:
    return json.loads(path.read_text())


def lock_packages(path: Path) -> dict:
    data = load_json(path)
    if not isinstance(data, dict) or "packages" not in data:
        fail(f"{path} is not an npm lockfile")
    return data["packages"]


def reverse_required_by(packages: dict, name: str) -> list[str]:
    found = []
    for lock_path, meta in packages.items():
        deps = meta.get("dependencies") or {}
        if name in deps:
            version = meta.get("version", "?")
            label = lock_path or "(root)"
            found.append(f"{label}@{version}")
    return found


def collect_outputs(repo: Path, extra: list[Path]) -> list[Path]:
    files: list[Path] = []
    roots = [repo / rel for rel in PINS["outputSearchRoots"]]
    roots.extend(extra)
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            files.append(root)
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in OUTPUT_SUFFIXES:
                files.append(path)
    return files


def scan_outputs(paths: list[Path]) -> list[str]:
    hits = []
    needles = PINS["blockedOutputNeedles"]
    for path in paths:
        try:
            text = path.read_text(errors="replace")
        except OSError as error:
            fail(f"cannot read output {path}: {error}")
        for needle in needles:
            if needle in text:
                hits.append(f"{path}: {needle}")
        if path.suffix == ".map":
            hits.extend(scan_source_map(path, text))
    return hits


def scan_source_map(path: Path, text: str) -> list[str]:
    hits = []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return hits
    sources = []
    if isinstance(data, dict):
        sources.extend(data.get("sources") or [])
        for section in data.get("sections") or []:
            sources.extend((section.get("map") or {}).get("sources") or [])
    blocked_names = [item["name"] for item in PINS["failingCheck"]["incompatible"]]
    for source in sources:
        for name in blocked_names:
            token = f"node_modules/{name}"
            if token in str(source).replace("\\", "/"):
                hits.append(f"{path}: source {source}")
    return hits


def inspect_package(root: Path, name: str, pin: dict) -> None:
    package_dir = root / "node_modules" / name
    if not package_dir.is_dir():
        fail(f"missing installed package {package_dir}")
    manifest = load_json(package_dir / "package.json")
    if manifest.get("name") != name:
        fail(f"{package_dir} name {manifest.get('name')} != {name}")
    if manifest.get("version") != pin["version"]:
        fail(f"{name} version {manifest.get('version')} != {pin['version']}")
    if manifest.get("license") != pin["npmLicense"]:
        fail(f"{name} npm license {manifest.get('license')} != {pin['npmLicense']}")
    files = [path for path in package_dir.rglob("*") if path.is_file()]
    if len(files) != pin["fileCount"]:
        fail(f"{name} file count {len(files)} != {pin['fileCount']}")
    for relative, expected in pin["files"].items():
        path = package_dir / relative
        if not path.is_file():
            fail(f"missing {name}/{relative}")
        actual = sha256_file(path)
        if actual != expected:
            fail(f"{name}/{relative} sha256 {actual} != {expected}")
    if name == "caniuse-lite":
        features = list((package_dir / "data" / "features").glob("*.js"))
        if len(features) != pin["featureFileCount"]:
            fail(f"caniuse-lite feature files {len(features)} != {pin['featureFileCount']}")
        agents = (package_dir / "data" / "agents.js").read_text()
        if not agents.startswith("module.exports="):
            fail("caniuse-lite data/agents.js is not the generated packed dataset")
    if name == "unicode-match-property-value-ecmascript":
        mappings = (package_dir / "data" / "mappings.js").read_text()
        if "Caucasian_Albanian" not in mappings:
            fail("unicode generated mappings.js lacks expected property-value data")
        if "Unicode License" in mappings or "UNICODE LICENSE" in mappings:
            fail("unicode generated mappings.js unexpectedly contains a Unicode license text")
        readme = (package_dir / "README.md").read_text()
        if "MIT" not in readme:
            fail("unicode README no longer states MIT")
        license_text = (package_dir / "LICENSE-MIT.txt").read_text()
        if "Permission is hereby granted, free of charge" not in license_text:
            fail("unicode LICENSE-MIT.txt is not the MIT grant")
    if name == "jsc-safe-url":
        source = (package_dir / "index.js").read_text()
        if "toJscSafeUrl" not in source:
            fail("jsc-safe-url index.js lacks toJscSafeUrl")
        license_text = (package_dir / "LICENSE").read_text()
        if not license_text.startswith("Zero-Clause BSD"):
            fail("jsc-safe-url LICENSE is not Zero-Clause BSD")
    if name == "caniuse-lite":
        license_text = (package_dir / "LICENSE").read_text()
        if "Creative Commons Attribution 4.0 International Public License" not in license_text:
            fail("caniuse-lite LICENSE is not CC-BY-4.0")
    if name in {"css-in-js-utils", "inline-style-prefixer"}:
        readme = (package_dir / "README.md").read_text()
        if "Documentation is licensed under" not in readme or "by/4.0" not in readme:
            fail(f"{name} README no longer carries the CC-BY-4.0 documentation sentence")
        license_text = (package_dir / "LICENSE").read_text()
        if "MIT" not in license_text:
            fail(f"{name} LICENSE is not MIT")


def check_docs(audit_root: Path) -> None:
    required = [
        "README.md",
        "RESULTS.md",
        "REMAINING-DECISIONS.md",
        "MAINTAINER-REVIEW.md",
    ]
    for name in required:
        path = audit_root / name
        if not path.is_file():
            fail(f"missing {path}")
        text = path.read_text()
        if NON_APPROVAL not in text:
            fail(f"{name} must state that this audit {NON_APPROVAL}")
        lowered = text.lower()
        if "this audit grants" in lowered and "approval" in lowered:
            if NON_APPROVAL not in text:
                fail(f"{name} approval wording is not fail-closed")


def check_policy(repo: Path) -> None:
    for relative, expected in PINS["policyFiles"].items():
        path = repo / relative
        actual = sha256_file(path)
        if actual != expected:
            fail(f"{relative} sha256 {actual} != pinned {expected}")
    allowed = load_json(repo / "licenses/allowed.json")
    if not {"0BSD", "MIT", "Unicode-3.0"}.issubset(allowed):
        fail("licenses/allowed.json lacks reviewed React licenses")
    for blocked in BLOCKED_LICENSE_IDS:
        if blocked in allowed:
            fail(f"licenses/allowed.json now contains {blocked}")
    workflow = (repo / ".github/workflows/security.yml").read_text()
    expected_allow = "allow-licenses: " + ", ".join(allowed)
    allow_lines = [line.strip() for line in workflow.splitlines()
                   if line.strip().startswith("allow-licenses:")]
    if allow_lines != [expected_allow]:
        fail("security.yml allow-licenses no longer matches the pinned policy")
    exceptions = [line.strip() for line in workflow.splitlines()
                  if "allow-dependencies-licenses" in line]
    packages = [f"pkg:npm/{name}" for name in NAME_CLEARANCES] + [
        f"pkg:pypi/{name}" for name in PYPI_CLEARANCES
    ]
    if exceptions != ["allow-dependencies-licenses: " + ", ".join(packages)]:
        fail("security.yml must scope license exclusions to the reviewed inputs")
    if "license-check: false" in workflow:
        fail("security.yml contains a license-check bypass")


def check_lockfiles(repo: Path) -> None:
    # The upstream action ignores versions and paths. Other npm graphs must
    # never inherit these four exclusions, even through nested dependencies.
    manifests = {"package.json", "package-lock.json", "npm-shrinkwrap.json",
                 "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb"}
    for directory, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules"}]
        for filename in manifests.intersection(files):
            path = Path(directory) / filename
            if path.relative_to(repo).as_posix() in PINS["lockfiles"]:
                continue
            data = path.read_bytes().lower()
            for name in NAME_CLEARANCES:
                if name.encode() in data:
                    fail(f"{path}: {name} outside its reviewed lockfile")

    for relative, expected in PINS["lockfiles"].items():
        path = repo / relative
        actual = sha256_file(path)
        if actual != expected:
            fail(f"{relative} sha256 {actual} != pinned {expected}")
    for name, pin in PINS["packages"].items():
        packages = lock_packages(repo / pin["lockfile"])
        meta = packages.get(pin["lockPath"])
        if not meta:
            fail(f"{pin['lockfile']} missing {pin['lockPath']}")
        if meta.get("version") != pin["version"]:
            fail(f"{name} lock version {meta.get('version')} != {pin['version']}")
        if meta.get("license") != pin["npmLicense"]:
            fail(f"{name} lock license {meta.get('license')} != {pin['npmLicense']}")
        if meta.get("resolved") != pin["resolved"]:
            fail(f"{name} resolved URL changed")
        if meta.get("integrity") != pin["integrity"]:
            fail(f"{name} integrity changed")
        required = reverse_required_by(packages, name)
        if required != pin["requiredBy"]:
            fail(f"{name} requiredBy {required} != {pin['requiredBy']}")


def check_evidence(audit_root: Path) -> None:
    for relative, expected in PINS["evidenceFiles"].items():
        path = audit_root / relative
        actual = sha256_file(path)
        if actual != expected:
            fail(f"{relative} sha256 {actual} != {expected}")
    excerpt = (audit_root / "evidence/pr-1858-dependency-review-licenses.txt").read_text()
    for item in PINS["failingCheck"]["incompatible"]:
        needle = f"{item['name']}@{item['version']}"
        if needle not in excerpt or item["githubLicense"] not in excerpt:
            fail(f"CI excerpt missing {needle} / {item['githubLicense']}")


def check_installed(repo: Path, require_packages: bool) -> str:
    client_modules = repo / "client" / "node_modules"
    scratch_modules = repo / "client" / "browser" / "scratch" / "node_modules"
    inspected = []
    for name, pin in PINS["packages"].items():
        root = repo / "client"
        if pin["lockfile"].endswith("scratch/package-lock.json"):
            root = repo / "client" / "browser" / "scratch"
        package_dir = root / "node_modules" / name
        if package_dir.is_dir():
            inspect_package(root, name, pin)
            inspected.append(name)
        elif require_packages:
            fail(f"--require-packages set but {package_dir} is absent")
    if inspected:
        return "inspected installed packages: " + ", ".join(inspected)
    if client_modules.exists() or scratch_modules.exists():
        fail("node_modules exists but none of the pinned blocked packages were found")
    return "installed packages absent; lockfile and evidence checks only"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--audit-root", type=Path, default=AUDIT_ROOT)
    parser.add_argument("--output", action="append", type=Path, default=[])
    parser.add_argument("--require-packages", action="store_true")
    parser.add_argument("--require-outputs", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo = args.repo.resolve()
    audit_root = args.audit_root.resolve()
    check_docs(audit_root)
    check_policy(repo)
    check_lockfiles(repo)
    check_evidence(audit_root)
    package_status = check_installed(repo, args.require_packages)
    outputs = collect_outputs(repo, [path.resolve() for path in args.output])
    if args.require_outputs and not outputs:
        fail("--require-outputs set but no bundle, map, or generated output was found")
    hits = scan_outputs(outputs)
    if hits:
        fail("blocked package data found in generated output:\n" + "\n".join(hits))
    print("PR 1858 npm license audit")
    print(package_status)
    if outputs:
        print(f"scanned {len(outputs)} generated output files; no configured markers found in scanned files")
    else:
        print("no generated client outputs in this checkout; source maps and bundles were not rebuilt")
    print("This check grants no license approval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
