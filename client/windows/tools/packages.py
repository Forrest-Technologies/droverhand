"""Checks each restored NuGet package against nuget.lock.json before anything is built from it.

python packages.py          compare
python packages.py --write  accept the restored packages after a reviewed version change
"""

import json
import sys
from pathlib import Path

WINDOWS = Path(__file__).resolve().parent.parent
LOCK = WINDOWS / "nuget.lock.json"


def restored() -> dict[str, str]:
    """Names each package with the SHA-512 that NuGet computed from the download."""
    found: dict[str, str] = {}
    folders = (WINDOWS / "app", WINDOWS / "node_modules/react-native-windows")
    for assets in (path for folder in folders for path in folder.rglob("project.assets.json")):
        value = json.loads(assets.read_text(encoding="utf8"))
        for name, library in value["libraries"].items():
            if library["type"] != "package":
                continue
            digest = next(path for path in library["files"] if path.endswith(".nupkg.sha512"))
            for root in value["packageFolders"]:
                file = Path(root) / library["path"] / digest
                if file.is_file():
                    found[name.lower()] = file.read_text(encoding="utf8").strip()
    return found


def main() -> None:
    found = restored()
    if "--write" in sys.argv:
        LOCK.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf8")
        return
    expected = json.loads(LOCK.read_text(encoding="utf8"))
    wrong = {name: digest for name, digest in found.items() if expected.get(name) != digest}
    if wrong or not found:
        raise SystemExit(f"Review these Windows packages: {json.dumps(wrong, indent=2)}")
    print(len(found), "Windows packages match nuget.lock.json")


if __name__ == "__main__":
    main()
