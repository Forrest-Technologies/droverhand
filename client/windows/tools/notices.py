"""Writes the notices for everything the Windows app ships.

python notices.py STAGE

It reads the staged app and the packages that the build restored. A component without a license
stops the build.
"""

import json
import sys
from pathlib import Path
from xml.etree import ElementTree

WINDOWS = Path(__file__).resolve().parents[1]
ROOT = WINDOWS.parents[1]
MODULES = WINDOWS / "node_modules"
NATIVE = MODULES / "react-native-windows"
# These packages name MIT and Meta in package.json and carry no license file of their own.
META = ("@react-native/", "metro-runtime")
# Restored for the build only. None of their files are in the app.
BUILD_ONLY = (
    "microsoft.sourcelink.",
    "microsoft.build.",
    "microsoft.netframework.referenceassemblies",
)
NAMES = ("license", "licence", "copying", "notice", "thirdpartynotices", "third-party")


def license_files(folder: Path) -> list[Path]:
    return sorted(
        path
        for path in folder.iterdir()
        if path.is_file()
        and path.name.lower().startswith(NAMES)
        and path.suffix.lower() in ("", ".txt", ".md", ".rst", ".bsd", ".apache", ".mit")
    )


def section(name: str, terms: str, files: list[Path]) -> str:
    if not files and not terms:
        raise SystemExit(f"{name} has no license")
    texts = [path.read_text(encoding="utf-8-sig", errors="replace").strip() for path in files]
    return "\n\n".join([f"{'=' * 80}\n{name}\n{terms}".rstrip(), *texts])


def javascript(stage: Path) -> list[str]:
    lock = json.loads((WINDOWS / "package-lock.json").read_text(encoding="utf8"))["packages"]
    sections = []
    for key in json.loads((stage / "Bundle/packages.json").read_text(encoding="utf8"))["packages"]:
        name = key.rpartition("node_modules/")[2]
        files = license_files(WINDOWS / key)
        if not files and name.startswith(META):
            files = license_files(MODULES / "react-native")
        if not files:
            raise SystemExit(f"{name} has no license file")
        sections.append(section(f"{name} {lock[key]['version']}", lock[key]["license"], files))
    return sections


def vendored() -> list[str]:
    sections = []
    for name in ("folly", "fmt", "fast-float"):
        files = license_files(NATIVE / "external" / name)
        sections.append(section(f"{name} (native code)", "", files))
    return sections


def packages() -> list[str]:
    found: dict[str, Path] = {}
    for assets in [
        *(WINDOWS / "app").rglob("project.assets.json"),
        *NATIVE.rglob("project.assets.json"),
    ]:
        value = json.loads(assets.read_text(encoding="utf8"))
        for name, library in value["libraries"].items():
            if library["type"] != "package" or name.lower().startswith(BUILD_ONLY):
                continue
            for root in value["packageFolders"]:
                if (Path(root) / library["path"]).is_dir():
                    found[name.replace("/", " ")] = Path(root) / library["path"]
    if not any(name.lower().startswith("microsoft.windowsappsdk") for name in found):
        raise SystemExit("The restored Windows packages were not found")
    return [
        section(name, terms(folder), license_files(folder))
        for name, folder in sorted(found.items())
    ]


def terms(folder: Path) -> str:
    metadata = ElementTree.parse(next(folder.glob("*.nuspec"))).getroot()  # noqa: S314 - packages.py checked its hash
    values = {element.tag.rpartition("}")[2]: element for element in metadata.iter()}
    lines = []
    for tag in ("copyright", "license", "licenseUrl", "projectUrl"):
        text = (values[tag].text or "").strip() if tag in values else ""
        if text and not (tag == "license" and values[tag].get("type") == "file"):
            lines.append(text)
    return "\n".join(lines)


def python(stage: Path) -> list[str]:
    desktop = stage / "Desktop"
    sections = [section("CPython", "", [desktop / "LICENSE.txt"])]
    for info in sorted((desktop / "packages").glob("*.dist-info")):
        name = info.name.removesuffix(".dist-info").replace("-", " ")
        nested = info / "licenses"
        files = license_files(info)
        if nested.is_dir():
            files += [path for path in sorted(nested.rglob("*")) if path.is_file()]
        if not files:
            raise SystemExit(f"{name} has no license file")
        sections.append(section(name, "", files))
    return sections


def main() -> None:
    stage = Path(sys.argv[1]).resolve()
    own = section("DroverHand", "", [ROOT / "NOTICE", ROOT / "LICENSE"])
    parts = [own, *javascript(stage), *vendored(), *packages(), *python(stage)]
    (stage / "THIRD-PARTY-NOTICES.txt").write_text("\n\n\n".join(parts) + "\n", encoding="utf8")
    print(f"{len(parts)} notices written")


if __name__ == "__main__":
    main()
