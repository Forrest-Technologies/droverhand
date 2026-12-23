"""Decide on the person's own computer whether a job's path is inside an offered folder."""

from __future__ import annotations

import ctypes
import errno
import os
import sys
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from drover.connector_cli.errors import ConnectorRefusedError
from drover.connector_cli.models import MAX_PATH_CHARACTERS, ConnectorFolder

OUTSIDE_SENTENCE: Final = "That path is outside the folders offered on this computer."
CONFIG_SENTENCE: Final = "That path is inside the connector's own settings, which no job can reach."
LINK_WRITE_SENTENCE: Final = "That path is a link. Write to the file it points to instead."
NO_FOLDER_SENTENCE: Final = "No folder is offered on this computer."

# Outside Windows, a backslash is an ordinary part of a name.
_SEPARATORS: Final = "/\\" if os.name == "nt" else "/"
# PATH_MAX on macOS.
_MACOS_PATH_BYTES: Final = 1024
_RESERVED_NAMES: Final = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
    }
)


class FolderGuard:
    """Resolve each path to what the file system would open and compare on a separator boundary."""

    def __init__(self, folders: Iterable[ConnectorFolder], config_folder: str | None) -> None:
        self._config_real = (
            _real_path(_absolute(config_folder)) if config_folder is not None else None
        )
        self._offered: list[tuple[ConnectorFolder, str]] = []
        for folder in folders:
            real = _real_path(_absolute(folder.path))
            if not os.path.isdir(real):
                raise ConnectorRefusedError(f"The folder {folder.path} does not exist.")
            if _same(_root(real), real):
                raise ConnectorRefusedError(
                    "The root of a drive cannot be offered. Offer a folder inside it."
                )
            if self._config_real is not None and _is_inside(real, self._config_real):
                raise ConnectorRefusedError(
                    "That folder holds the connector's own settings, so it cannot be offered."
                )
            self._offered.append((ConnectorFolder(folder.name, real), real))

    @property
    def folders(self) -> tuple[ConnectorFolder, ...]:
        return tuple(item for item, _ in self._offered)

    def resolve(self, path: str, *, write: bool = False, base_folder: str | None = None) -> str:
        self._refuse_malformed(path)
        start = base_folder if base_folder is not None else self._first_folder()
        full = (
            _absolute(path) if os.path.isabs(path) else os.path.abspath(os.path.join(start, path))
        )
        real = _real_path(full)
        if self._config_real is not None and _is_inside(real, self._config_real):
            raise ConnectorRefusedError(CONFIG_SENTENCE)
        if not any(_is_inside(real, folder) for _, folder in self._offered):
            raise ConnectorRefusedError(OUTSIDE_SENTENCE)
        if write and _is_link(full):
            raise ConnectorRefusedError(LINK_WRITE_SENTENCE)
        return real

    def resolve_folder(self, folder: str | None) -> str:
        if folder is None or not folder.strip():
            return self._first_folder()
        for item, real in self._offered:
            if item.name == folder:
                return real
        real = self.resolve(folder)
        if os.path.isdir(real):
            return real
        raise ConnectorRefusedError(f"There is no folder at {folder}.")

    def _first_folder(self) -> str:
        if self._offered:
            return self._offered[0][1]
        raise ConnectorRefusedError(NO_FOLDER_SENTENCE)

    @staticmethod
    def _refuse_malformed(path: str) -> None:
        if not path or not path.strip():
            raise ConnectorRefusedError("A path is needed.")
        if len(path) > MAX_PATH_CHARACTERS or any(
            unicodedata.category(character) == "Cc" for character in path
        ):
            raise ConnectorRefusedError("That path is too long or holds characters a path cannot.")
        if os.name == "nt":
            _refuse_windows_forms(path)


def _real_path(full: str) -> str:
    try:
        real = os.path.realpath(full)
        return _macos_spelling(real) if sys.platform == "darwin" else real
    except (OSError, ValueError) as error:
        raise ConnectorRefusedError(OUTSIDE_SENTENCE) from error


def _macos_spelling(real: str) -> str:
    """Spell a path as the disk does.

    Most Mac disks open a file under any capitalization, and Python keeps the caller's. Compared
    as text, another spelling would then reach the connector's own settings.
    """
    system = ctypes.CDLL(None, use_errno=True)
    system.realpath.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
    system.realpath.restype = ctypes.c_char_p
    found = ctypes.create_string_buffer(_MACOS_PATH_BYTES)
    known, missing = real, ""
    while not system.realpath(os.fsencode(known), found):
        error = ctypes.get_errno()
        # Only a part that does not exist yet has no spelling. Every other failure is a refusal.
        if error not in (errno.ENOENT, errno.ENOTDIR) or known == os.sep:
            raise OSError(error, os.strerror(error))
        known, name = os.path.split(known)
        missing = os.path.join(name, missing) if missing else name
    return os.path.join(os.fsdecode(found.value), missing) if missing else os.fsdecode(found.value)


def _absolute(path: str) -> str:
    return os.path.abspath(path)


def _is_link(full: str) -> bool:
    if os.path.islink(full):
        return True
    return Path(full).is_junction()


def _root(path: str) -> str:
    if os.name == "nt":
        drive, _ = os.path.splitdrive(path)
        return drive + os.sep if drive else os.sep
    return os.sep


def _trimmed(path: str) -> str:
    root = _root(path)
    if len(path) <= len(root):
        return path
    return path.rstrip(_SEPARATORS)


def _same(left: str, right: str) -> bool:
    return _trimmed(left) == _trimmed(right)


def _is_inside(path: str, folder: str) -> bool:
    trimmed = _trimmed(folder)
    if _same(path, trimmed):
        return True
    if len(path) <= len(trimmed) or not path.startswith(trimmed):
        return False
    if trimmed.endswith(tuple(_SEPARATORS)):
        return True
    return path[len(trimmed)] in _SEPARATORS


def _refuse_windows_forms(path: str) -> None:
    normalized = path.replace("/", "\\")
    if normalized.startswith("\\\\"):
        raise ConnectorRefusedError("Network, device and long-prefix paths cannot be used here.")
    if (
        len(normalized) >= 2
        and normalized[1] == ":"
        and (len(normalized) == 2 or normalized[2] != "\\")
    ):
        raise ConnectorRefusedError(
            "A path that names a drive must be the full path, like C:\\folder\\file."
        )
    start = 2 if len(normalized) >= 2 and normalized[1] == ":" else 0
    if normalized.find(":", start) >= 0:
        raise ConnectorRefusedError("A path cannot name a stream of a file.")
    for part in normalized.split("\\"):
        if not part:
            continue
        stem = part.split(".")[0].rstrip(" ")
        if stem.upper() in _RESERVED_NAMES:
            raise ConnectorRefusedError(f"{part} is a name Windows keeps for a device.")
