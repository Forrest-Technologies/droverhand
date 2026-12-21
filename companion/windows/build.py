"""Build from the selected architecture's complete Windows Python installation."""

import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = Path(sys.base_prefix)
TARGET = {"win-amd64": "x64", "win-arm64": "arm64"}[sysconfig.get_platform()]
NAME = "DroverHand-Windows-" + TARGET
OUTPUT = HERE / "dist"


def dependencies(dest: Path) -> None:
    lock = tomllib.loads((ROOT / "backend/uv.lock").read_text(encoding="utf8"))
    names = {"aiohttp", "pillow"}
    packages = {entry["name"]: entry for entry in lock["package"]}
    pending = list(names)
    while pending:
        package = packages[pending.pop()]
        for item in package.get("dependencies", []):
            if item["name"] not in names:
                names.add(item["name"])
                pending.append(item["name"])
    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "wheels.txt"
        requirements.write_text(
            "\n".join(
                name
                + "=="
                + packages[name]["version"]
                + " "
                + " ".join(
                    "--hash=" + wheel["hash"] for wheel in packages[name]["wheels"]
                )
                for name in sorted(names)
            ),
            encoding="utf8",
        )
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                sys.executable,
                "--target",
                str(dest),
                "--only-binary",
                ":all:",
                "--require-hashes",
                "--no-deps",
                "-r",
                str(requirements),
            ],
            check=True,
        )


def build(dest: Path) -> None:
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Use CPython 3.13")
    dest.mkdir()
    for path in [*BASE.glob("*.dll"), BASE / "LICENSE.txt"]:
        shutil.copy(path, dest)
    ignore = shutil.ignore_patterns(
        "__pycache__",
        "site-packages",
        "test",
        "tests",
        "idlelib",
        "ensurepip",
        "_test*",
        "turtledemo",
        "*.pdb",
    )
    for part in ("DLLs", "Lib", "tcl"):
        shutil.copytree(BASE / part, dest / part, ignore=ignore)
    (dest / "python313._pth").write_text(".\nDLLs\nLib\npackages\n", encoding="ascii")
    dependencies(dest / "packages")
    for name in ("connector_cli", "desktop_screen"):
        shutil.copytree(
            ROOT / "backend/drover" / name, dest / "drover" / name, ignore=ignore
        )
    for file in (
        "providers/transport.py",
        "files/screen_images.py",
        "connectors/clipboard_text.py",
    ):
        target = dest / "drover" / file
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "backend/drover" / file, target)
    for name in ("NOTICE", "LICENSE"):
        shutil.copy(ROOT / name, dest)
    shutil.copy(HERE / "companion.py", dest)
    shutil.copy(ROOT / "assets/brandkit/03-platforms/windows/DroverHand.ico", dest)
    (dest / "icon.rc").write_text('1 ICON "DroverHand.ico"\n', encoding="ascii")
    subprocess.run(["rc", "/nologo", "icon.rc"], cwd=dest, check=True)
    subprocess.run(
        [
            "cl",
            "/nologo",
            "/MT",
            "/O2",
            "/I" + str(BASE / "include"),
            str(HERE / "main.c"),
            "/Fe:DroverHand.exe",
            "/link",
            "/SUBSYSTEM:WINDOWS",
            "/LIBPATH:" + str(BASE / "libs"),
            "user32.lib",
            "icon.res",
        ],
        cwd=dest,
        check=True,
    )
    for file in ("main.obj", "icon.res", "icon.rc"):
        (dest / file).unlink()


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as tmp:
        folder = Path(tmp) / NAME
        build(folder)
        shutil.copy(BASE / "python.exe", folder)
        subprocess.run(
            [str(folder / "python.exe"), "-B", str(HERE / "test_companion.py")],
            check=True,
        )
        # Windows may retain the image briefly after the test process exits.
        for attempt in range(51):
            try:
                (folder / "python.exe").unlink()
                break
            except PermissionError:
                if attempt == 50:
                    raise
                time.sleep(0.1)
        print(shutil.make_archive(str(OUTPUT / NAME), "zip", tmp, NAME))
