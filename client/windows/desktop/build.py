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
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "client/desktop"))

import package

BASE = Path(sys.base_prefix)
PROGRAM = "DroverHandDesktop.exe"


def build(dest: Path) -> None:
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Use CPython 3.13")
    if sysconfig.get_platform() not in ("win-amd64", "win-arm64"):
        raise RuntimeError("Use CPython for 64-bit Windows")
    dest.mkdir(parents=True)
    for path in [*BASE.glob("*.dll"), BASE / "LICENSE.txt"]:
        shutil.copy(path, dest)
    ignore = shutil.ignore_patterns(*package.UNUSED, "tcl*.dll", "tk*.dll", "*.pdb", "*.lib")
    for part in ("DLLs", "Lib"):
        shutil.copytree(BASE / part, dest / part, ignore=ignore)
    (dest / "python313._pth").write_text(".\nDLLs\nLib\npackages\n", encoding="ascii")
    package.add(dest)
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
