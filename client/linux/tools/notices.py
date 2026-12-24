"""Writes the notices for everything that the Linux app ships.

python3 notices.py STAGE

It reads the staged app and notices/components.json, which lists the native code compiled into the
app. System libraries, such as GTK, come from the person's system and are not in the app. A
component whose terms nobody accepted stops the build.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

LINUX = Path(__file__).resolve().parents[1]
CLIENT = LINUX.parent
ROOT = CLIENT.parent
MODULES = LINUX / "node_modules"
sys.path[:0] = [str(CLIENT / "desktop"), str(CLIENT / "audit")]

import desktop_notices
import native_notices

# These packages name MIT and Meta in package.json and carry no license file of their own.
META = ("@react-native/", "metro-runtime")
NAMES = ("license", "licence", "copying", "notice")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf8"))


def section(name: str, terms: str, files: list[Path]) -> str:
    texts = [native_notices.notice_text(path) for path in files]
    if not texts or not all(text.strip() for text in texts):
        raise SystemExit(f"{name} has no license text.")
    return "\n\n".join([f"{'=' * 80}\n{name} ({terms})", *texts])


def version(source: str) -> str:
    """The version as built. The package lock and sources.json hold it, so it cannot go stale here."""
    kind, _, name = source.partition(":")
    if kind == "npm":
        return read(MODULES / name / "package.json")["version"]
    if kind == "source":
        return read(LINUX / "sources.json")[name]["version"]
    return source


def native() -> list[str]:
    inventory = read(LINUX / "notices/components.json")
    allowed = native_notices.permitted_terms() | set(inventory["accepted"])
    sections = []
    for item in inventory["components"]:
        unknown = set(item["terms"]) - allowed
        if unknown:
            raise SystemExit(f"{item['name']} carries terms that nobody accepted: {', '.join(sorted(unknown))}")
        name = f"{item['name']} {version(item['version'])}"
        sections.append(section(name, " AND ".join(item["terms"]), [CLIENT / text for text in item["texts"]]))
    return sections


def javascript(stage: Path) -> list[str]:
    """The packages in the bundle. bundle.cjs checked their terms and wrote down their names."""
    lock = read(LINUX / "package-lock.json")["packages"]
    listed = stage / "packages.json"
    sections = []
    for key in read(listed)["packages"]:
        folder = LINUX / key
        files = sorted(path for path in folder.iterdir() if path.is_file() and path.name.lower().startswith(NAMES))
        name = key.rpartition("node_modules/")[2]
        if not files and name.startswith(META):
            files = [MODULES / "react-native/LICENSE"]
        sections.append(section(f"{name} {lock[key]['version']}", lock[key]["license"], files))
    listed.unlink()
    return sections


def main() -> None:
    stage = Path(sys.argv[1]).resolve()
    own = section("DroverHand", "Apache-2.0", [ROOT / "NOTICE", ROOT / "LICENSE"])
    parts = [own, *native(), *javascript(stage), desktop_notices.render(stage / "Desktop", "linux")]
    (stage / "THIRD-PARTY-NOTICES.txt").write_text("\n\n\n".join(parts) + "\n", encoding="utf8")
    print(f"{len(parts)} parts of the notices written")


if __name__ == "__main__":
    main()
