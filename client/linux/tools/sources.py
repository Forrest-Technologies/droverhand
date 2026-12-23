"""Fetches the C++ sources that the Linux app compiles, each at the commit in sources.json.

python3 sources.py FOLDER

Basalt's bootstrap.sh would take them from tags, which their owners can move. It skips a source
that is here already, so this runs first. bootstrap.sh stops when its versions are not these.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LINUX = Path(__file__).resolve().parents[1]
CORE = LINUX / "node_modules/basalt-core"


def pinned() -> dict[str, dict]:
    return json.loads((LINUX / "sources.json").read_text(encoding="utf8"))


def check_versions(sources: dict[str, dict]) -> None:
    """A new React Native or Basalt can want other sources. The pins must change with it."""
    script = (CORE / "native/bootstrap.sh").read_text(encoding="utf8")
    react_native = json.loads((LINUX / "node_modules/react-native/package.json").read_text(encoding="utf8"))["version"]
    minor = react_native.rpartition(".")[0]
    supported = json.loads((CORE / "supported-versions.json").read_text(encoding="utf8"))["supported"]
    wanted = {
        "ReactCxxPlatform": react_native,
        "hermes": next(item["hermes"] for item in supported if item["reactNative"] == minor),
    }
    for name, variable in (("folly", "FOLLY"), ("fast_float", "FAST_FLOAT"), ("nlohmann_json", "NLOHMANN")):
        wanted[name] = script.split(f'\n{variable}_VERSION="', 1)[1].split('"', 1)[0]
    changed = {name: version for name, version in wanted.items() if sources[name]["version"] != version}
    if changed or wanted.keys() != sources.keys():
        raise SystemExit(f"Basalt wants other sources than sources.json pins: {changed}")


def git(folder: Path, *arguments: str) -> str:
    # The configuration of this computer could replace the address or run a program.
    clean = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", *arguments], cwd=folder, env=clean, check=True, stdout=subprocess.PIPE, text=True).stdout


def fetch(name: str, source: dict, folder: Path) -> None:
    target = folder / name
    stamp = target / ".commit"
    if stamp.is_file() and stamp.read_text(encoding="utf8") == source["commit"]:
        return
    shutil.rmtree(target, ignore_errors=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp) / "checkout"
        work.mkdir()
        git(work, "init", "--quiet")
        git(work, "remote", "add", "origin", source["repository"])
        if "." not in source["keep"]:
            git(work, "sparse-checkout", "set", "--no-cone", *(f"/{path}/" for path in source["keep"]))
        # Git computes this commit from the content, so nobody can put other files behind it.
        git(work, "fetch", "--quiet", "--depth", "1", "--filter=blob:none", "origin", source["commit"])
        git(work, "checkout", "--quiet", "FETCH_HEAD")
        if git(work, "rev-parse", "HEAD").strip() != source["commit"]:
            raise SystemExit(f"{name} is not the pinned commit.")
        shutil.rmtree(work / ".git")
        done = Path(tmp) / "done"
        for path, place in source["keep"].items():
            (done / place).parent.mkdir(exist_ok=True)
            (work / path).rename(done / place)
        # bootstrap.sh looks for this file.
        (done / ".version").write_text(source["version"] + "\n", encoding="utf8")
        (done / ".commit").write_text(source["commit"], encoding="utf8")
        done.rename(target)
    print(f"{name} {source['version']} at {source['commit']}")


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    sources = pinned()
    check_versions(sources)
    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda item: fetch(*item, folder), sources.items()))


if __name__ == "__main__":
    main()
