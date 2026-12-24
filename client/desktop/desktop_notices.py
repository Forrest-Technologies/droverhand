"""The third-party notices of the desktop helper in the Mac and Linux apps.

components.json lists CPython and the libraries built into the pinned runtime. An entry with
"systems" is not in the runtime of the others. The Python packages
carry their own license files. Terms outside licenses/allowed.json stop the build.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from email.parser import HeaderParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "audit"))

import native_notices

# These releases name their license in words instead of an SPDX identifier.
WORDS = {"Apache 2.0": "Apache-2.0", "Apache License 2.0": "Apache-2.0"}


def components(system: str) -> list[dict]:
    listed = native_notices.load_inventory(HERE / "components.json")
    native_notices.require_inventory(listed, [])
    return [item for item in listed if system in item.get("systems", [system])]


def scope() -> dict:
    """What a maintainer reviews before the Mac preview may ship it."""
    listed = components("macos")
    pin = json.loads((HERE / "python.json").read_text(encoding="utf-8"))
    return {
        "runtime": {**pin, "runtimes": {name: item for name, item in pin["runtimes"].items() if name.startswith("macos-")}},
        "components": listed,
        "texts": {
            name: hashlib.sha256((HERE / "licenses" / name).read_bytes()).hexdigest()
            for component in listed for name in component["texts"]
        },
    }


def package(info: Path) -> str:
    metadata = HeaderParser().parsestr((info / "METADATA").read_text(encoding="utf-8"))
    name = f"{metadata['Name']} {metadata['Version']}"
    terms = metadata["License-Expression"] or metadata["License"] or ""
    terms = WORDS.get(terms, terms)
    unknown = set(re.split(r" (?:AND|OR) ", terms)) - native_notices.permitted_terms()
    if unknown:
        raise SystemExit(f"{name} carries terms outside licenses/allowed.json: {', '.join(sorted(unknown))}")
    texts = [info / "licenses" / file for file in metadata.get_all("License-File", [])]
    if not texts:
        raise SystemExit(f"{name} has no license file.")
    return heading(name, terms, texts)


def heading(name: str, terms: str, texts: list[Path]) -> str:
    return "\n\n".join([f"----- {name} ({terms}) -----", *map(native_notices.notice_text, texts)])


def render(helper: Path, system: str = "macos") -> str:
    packages = sorted((helper / "packages").glob("*.dist-info"))
    if not packages:
        raise SystemExit(f"{helper} holds no Python packages.")
    listed = [
        heading(f"{item['name']} {item['version']}", " AND ".join(item["terms"]),
                [HERE / "licenses" / name for name in item["texts"]])
        for item in components(system)
    ]
    return "\n\n".join([*listed, *map(package, packages)])
