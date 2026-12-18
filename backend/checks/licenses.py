"""Check locked, installed wheel metadata and enrich the uv runtime CycloneDX inventory."""

import argparse
import json
import re
import sys
import tomllib
from importlib.metadata import metadata
from pathlib import Path

ALLOWED = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "PostgreSQL", "MS-PL"}
EXCEPTIONS = {
    ("aiohappyeyeballs", "2.7.1", "PSF-2.0"),
    ("typing-extensions", "4.16.0", "PSF-2.0"),
    ("regex", "2026.12.10", "Apache-2.0 AND CNRI-Python"),
    ("pillow", "13.0.0", "MIT-CMU"),
    ("cffi", "2.1.1", "MIT-0"),
}
# Approved for the development environment only. verify() refuses them in a serving image.
DEVELOPMENT_EXCEPTIONS = {
    ("certifi", "2026.11.20", "MPL-2.0"),
    ("pathspec", "1.1.1", "MPL-2.0"),
}
DEVELOPMENT_ONLY = {name for name, _, _ in DEVELOPMENT_EXCEPTIONS}
CLASSIFIERS = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}


def license_expression(name: str, version: str) -> str:
    info = metadata(name)
    if info["Version"] != version:
        raise ValueError(f"Installed version mismatch for {name}")
    value = info.get("License-Expression") or info.get("License")
    if value:
        return "Apache-2.0" if value == "Apache 2.0" else value
    matches = [CLASSIFIERS[item] for item in info.get_all("Classifier", []) if item in CLASSIFIERS]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous license for {name}")
    return matches[0]


def approved(name: str, version: str, expression: str, runtime: bool) -> bool:
    if (name, version, expression) in EXCEPTIONS:
        return True
    if not runtime and (name, version, expression) in DEVELOPMENT_EXCEPTIONS:
        return True
    return all(part in ALLOWED for part in re.split(" AND | OR ", expression))


def verify(path: Path) -> list[str]:
    lock = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))
    sbom = json.loads(path.read_bytes())
    runtime = {c["name"]: c for c in sbom["components"]}
    if not runtime or sbom["bomFormat"] != "CycloneDX":
        raise ValueError("No runtime inventory")
    if DEVELOPMENT_ONLY & runtime.keys():
        raise ValueError("Development-only dependencies in serving image")
    failures = []
    seen = set()
    for package in lock["package"]:
        name = package["name"]
        version = package["version"]
        if name == "drover-backend":
            continue
        if package["source"] != {"registry": "https://pypi.org/simple"} or not package["wheels"]:
            raise ValueError(f"Expected wheel artifacts from PyPI for {name}")
        for artifact in package["wheels"]:
            if not re.fullmatch("sha256:[a-f0-9]{64}", artifact["hash"]):
                raise ValueError(f"Missing wheel digest for {name}")
        if name == "colorama" and sys.platform != "win32" and name not in runtime:
            continue
        expression = license_expression(name, version)
        if name in runtime:
            if runtime[name]["version"] != version:
                raise ValueError(f"Runtime version mismatch for {name}")
            runtime[name]["licenses"] = [{"expression": expression}]
            seen.add(name)
        if not approved(name, version, expression, name in runtime):
            failures.append(f"{name} {version} requires review ({expression})")
    if seen != runtime.keys():
        raise ValueError("Unexpected runtime package")
    path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")
    print(f"Checked {len(seen)} runtime packages and the locked development environment")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sbom", type=Path)
    problems = verify(parser.parse_args().sbom)
    if problems:
        sys.exit("\n".join(problems))
