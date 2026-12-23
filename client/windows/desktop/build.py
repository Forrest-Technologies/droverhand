"""Packages the desktop helper with its own Python for one processor family.

python build.py DESTINATION

Run it with a complete CPython 3.13 for Windows of the target processor family, from a command
prompt that has the C++ compiler for that family.
"""

import shutil
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = Path(sys.base_prefix)
PROGRAM = "DroverHandDesktop.exe"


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
                + " ".join("--hash=" + wheel["hash"] for wheel in packages[name]["wheels"])
                for name in sorted(names)
            ),
            encoding="utf8",
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-compile",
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
    if sysconfig.get_platform() not in ("win-amd64", "win-arm64"):
        raise RuntimeError("Use CPython for 64-bit Windows")
    dest.mkdir(parents=True)
    for path in [*BASE.glob("*.dll"), BASE / "LICENSE.txt"]:
        shutil.copy(path, dest)
    ignore = shutil.ignore_patterns(
        "__pycache__",
        "site-packages",
        "test",
        "tests",
        "idlelib",
        "ensurepip",
        "tkinter",
        "turtle.py",
        "turtledemo",
        "_tkinter*",
        "tcl*.dll",
        "tk*.dll",
        "_test*",
        "*.pdb",
        "*.lib",
    )
    for part in ("DLLs", "Lib"):
        shutil.copytree(BASE / part, dest / part, ignore=ignore)
    (dest / "python313._pth").write_text(".\nDLLs\nLib\npackages\n", encoding="ascii")
    dependencies(dest / "packages")
    for name in ("connector_cli", "desktop_screen"):
        shutil.copytree(ROOT / "backend/drover" / name, dest / "drover" / name, ignore=ignore)
    for file in (
        "providers/transport.py",
        "files/screen_images.py",
        "connectors/clipboard_text.py",
    ):
        target = dest / "drover" / file
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "backend/drover" / file, target)
    shutil.copy(HERE / "helper.py", dest)
    compile_program(dest)


def compile_program(dest: Path) -> None:
    icon = ROOT / "assets/brandkit/03-platforms/windows/DroverHand.ico"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copy(icon, work)
        # Bots are refused every program named DroverHand, so the name must stay in the file.
        (work / "helper.rc").write_text(
            '1 ICON "DroverHand.ico"\n'
            "1 VERSIONINFO\nBEGIN\n"
            'BLOCK "StringFileInfo"\nBEGIN\nBLOCK "040904B0"\nBEGIN\n'
            'VALUE "FileDescription", "DroverHand desktop control\\0"\n'
            'VALUE "ProductName", "DroverHand\\0"\n'
            'VALUE "CompanyName", "Forrest Technologies\\0"\n'
            "END\nEND\n"
            'BLOCK "VarFileInfo"\nBEGIN\nVALUE "Translation", 0x409, 1200\nEND\nEND\n',
            encoding="ascii",
        )
        subprocess.run(["rc", "/nologo", "helper.rc"], cwd=work, check=True)
        subprocess.run(
            [
                "cl",
                "/nologo",
                "/MT",
                "/O2",
                "/W3",
                "/guard:cf",
                "/I" + str(BASE / "include"),
                str(HERE / "main.c"),
                "/Fe:" + str(dest / PROGRAM),
                "/link",
                "/SUBSYSTEM:WINDOWS",
                "/LIBPATH:" + str(BASE / "libs"),
                "user32.lib",
                "helper.res",
            ],
            cwd=work,
            check=True,
        )
    for file in dest.glob(PROGRAM.replace(".exe", ".*")):
        if file.suffix != ".exe":
            file.unlink()


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
