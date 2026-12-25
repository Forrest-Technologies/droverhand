"""Adds DroverHand's own code and its Python packages to a desktop helper.

python package.py DESTINATION [WHEEL_PLATFORM]

Run it with the CPython 3.13 that the helper ships. The versions and hashes come from the
server's lock file, so a helper and a server never hold different releases of one package.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
PACKAGES = ("aiohttp", "pillow")
FOLDERS = ("connector_cli", "desktop_overlay", "desktop_screen")
FILES = ("providers/transport.py", "files/screen_images.py", "connectors/clipboard_text.py")
# Parts of Python that need a window toolkit, a terminal or a test run.
UNUSED = (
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
    "_test*",
)


def requirements() -> str:
    """Each package that the helper needs, with the hash of every wheel in the lock file."""
    # The Mac build reads the lists above with Apple's older Python, which has no tomllib.
    import tomllib

    lock = tomllib.loads((BACKEND / "uv.lock").read_text(encoding="utf8"))
    packages = {entry["name"]: entry for entry in lock["package"]}
    names = set(PACKAGES)
    pending = list(names)
    while pending:
        for item in packages[pending.pop()].get("dependencies", []):
            if item["name"] not in names:
                names.add(item["name"])
                pending.append(item["name"])
    return "\n".join(
        " ".join(
            [
                f"{name}=={packages[name]['version']}",
                *(f"--hash={wheel['hash']}" for wheel in packages[name]["wheels"]),
            ]
        )
        for name in sorted(names)
    )


def install(dest: Path, platform: str | None) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        listed = Path(tmp) / "wheels.txt"
        listed.write_text(requirements(), encoding="utf8")
        command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]
        command += ["--no-compile", "--target", str(dest), "--only-binary", ":all:"]
        command += ["--require-hashes", "--no-deps", "-r", str(listed)]
        if platform:
            # Without this, pip picks a wheel for the computer that builds, which can be newer.
            command += ["--platform", platform]
        subprocess.run(command, check=True)


def own_files() -> dict[str, Path]:
    """DroverHand's own code by its place in the helper. The Mac signing tools compare with it."""
    source = BACKEND / "drover"
    found = [source / file for file in FILES]
    for name in FOLDERS:
        found += [
            path
            for path in (source / name).rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        ]
    own = {f"drover/{path.relative_to(source).as_posix()}": path for path in found}
    return {"helper.py": HERE / "helper.py", **own}


def add(dest: Path, platform: str | None = None) -> None:
    install(dest / "packages", platform)
    for place, source in own_files().items():
        target = dest / place
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target)


if __name__ == "__main__":
    add(Path(sys.argv[1]).resolve(), *sys.argv[2:3])
