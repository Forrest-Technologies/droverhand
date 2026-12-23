"""Builds the desktop helper with its own Python for the Mac and Linux apps.

python3 build.py DESTINATION

It needs a C compiler, which is Xcode's on a Mac, and network access. Every download is checked
against a committed hash. Windows has its own build, in client/windows/desktop.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from package import UNUSED

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / "python.json").read_text(encoding="utf8"))
SOURCE = "https://github.com/astral-sh/python-build-standalone/releases/download"
PROGRAM = "DroverHandDesktop"
MINIMUM_MACOS = "14.0"
CODE_MAGIC = {bytes.fromhex(magic) for magic in ("cffaedfe", "cefaedfe", "feedfacf", "feedface", "cafebabe", "cafebabf",
                                                 "7f454c46")}
PYTHON_LIBRARY = {"Darwin": "libpython3.13.dylib", "Linux": "libpython3.13.so.1.0"}
# Terminal screens and on-disk databases, each with a library of its own. The helper uses none.
LEFT_OUT = (*UNUSED, "config-3.13-*", "pydoc_data", "curses", "_curses*", "readline*", "dbm", "_dbm*",
            "sqlite3", "_sqlite3*", "xx*", "_xx*")


def system() -> str:
    machine = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    name = f"{platform.system().replace('Darwin', 'macos').lower()}-{machine}"
    if name not in PIN["runtimes"]:
        raise SystemExit(f"There is no desktop helper for {name}.")
    return name


def download(name: str, folder: Path) -> Path:
    """The pinned Python, from the folder in DROVER_DOWNLOADS when it is there already."""
    runtime = PIN["runtimes"][name]
    file = f"cpython-{PIN['version']}+{PIN['release']}-{runtime['target']}-install_only_stripped.tar.gz"
    kept = os.environ.get("DROVER_DOWNLOADS")
    archive = (Path(kept) if kept else folder) / file
    if not archive.is_file():
        archive.parent.mkdir(parents=True, exist_ok=True)
        part = archive.with_suffix(".part")
        url = f"{SOURCE}/{PIN['release']}/{file.replace('+', '%2B')}"
        subprocess.run(
            ["curl", "--proto", "=https", "--proto-redir", "=https", "--retry", "3", "-fLsS",
             "--max-filesize", str(runtime["size"]), url, "-o", str(part)],
            check=True,
        )
        part.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != runtime["sha256"]:
        raise SystemExit(f"{archive} does not match its committed SHA-256.")
    return archive


def code(name: str) -> list[str]:
    """The programs and libraries of the helper, as reviewed. The signing tools sign no others."""
    return (HERE / f"code-{name}.txt").read_text(encoding="utf8").splitlines()


def is_code(path: Path) -> bool:
    """Whether a file holds a program or library, whatever its name says."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as file:
        return file.read(4) in CODE_MAGIC


def check_code(dest: Path, name: str) -> None:
    if any(path.is_symlink() for path in dest.rglob("*")):
        raise SystemExit("The desktop helper must hold no links.")
    found = {str(path.relative_to(dest)) for path in dest.rglob("*") if is_code(path)}
    changed = sorted(found ^ set(code(name)))
    if changed:
        raise SystemExit(f"Review this code and correct code-{name}.txt: {', '.join(changed)}")


def compile_program(dest: Path, python: Path) -> None:
    if platform.system() == "Linux":
        # The older kind of search path. LD_LIBRARY_PATH would come before the newer one, and a
        # person can have another Python there.
        compiler = [os.environ.get("CC", "cc"), "-Wl,--disable-new-dtags"]
        beside = "$ORIGIN"
    else:
        compiler = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", f"-mmacosx-version-min={MINIMUM_MACOS}"]
        beside = "@executable_path"
    subprocess.run(
        [*compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         "-isystem", str(python / "include/python3.13"), str(HERE / "main.c"),
         "-L", str(python / "lib"), "-lpython3.13", f"-Wl,-rpath,{beside}/python/lib",
         "-o", str(dest / PROGRAM)],
        check=True,
    )


def build(dest: Path) -> None:
    if dest.exists():
        raise SystemExit(f"{dest} already exists. Choose a new folder.")
    name = system()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        subprocess.run(["tar", "-xf", str(download(name, work)), "-C", str(work)], check=True)
        python = work / "python"
        library = dest / "python/lib"
        shutil.copytree(
            python / "lib/python3.13", library / "python3.13", ignore=shutil.ignore_patterns(*LEFT_OUT)
        )
        shutil.copy(python / "lib" / PYTHON_LIBRARY[platform.system()], library)
        compile_program(dest, python)
        interpreter = [str(python / "bin/python3.13"), "-I", "-B"]
        subprocess.run([*interpreter, str(HERE / "package.py"), str(dest), PIN["runtimes"][name]["wheels"]], check=True)
        # Nothing may write into a signed app, so the compiled files ship with it. They are read
        # without a look at the source file, whose time stamp a disk image does not keep.
        subprocess.run(
            [*interpreter, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
             "-s", str(dest), str(dest)],
            check=True,
        )
    check_code(dest, name)
    print(f"Built {dest / PROGRAM}")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
