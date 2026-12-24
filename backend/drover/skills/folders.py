"""Read skill folders out of an archive someone else packed. Everything here is untrusted: a path,
a size and a kind are checked before a byte is kept, and unpacking stops at the limits."""

import gzip
import io
import stat
import tarfile
import unicodedata
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import IO

from drover.policy import UNLIMITED
from drover.skills.document import FILE_NAME, SkillProblem

NOT_A_SKILL = "No SKILL.md found at this address."
_UNSAFE_PATH = "This archive has a file path that is not safe to use."
_CROWDED = "This archive has too many files to read."
_UNREADABLE = "This archive is damaged or uses a format that cannot be read."
_LINK = "is a link or a device, not a file"
_MAX_ENTRIES = 20_000
_MAX_PATH = 500
_CHUNK = 64 * 1024
_ZIP = b"PK\x03\x04"
_ZIP_LISTED = b"PK\x01\x02"
_GZIP = b"\x1f\x8b"


@dataclass(frozen=True, slots=True)
class ImportLimits:
    """The most bytes one import may have, fetched and again unpacked, and the most files."""

    bytes: int
    files: int

    def too_large(self, what: str) -> SkillProblem:
        size = f"{self.bytes / (1 << 20):,.1f}".removesuffix(".0") + " MB"
        if self.bytes < 1 << 20:
            size = f"{self.bytes:,} bytes"
        return SkillProblem(f"{what} than this server lets a skill import be ({size}).")


@dataclass(frozen=True, slots=True)
class SkillFolder:
    """One skill as it was packed. ``path`` is its folder in the source, empty for the top."""

    path: str
    document: str
    others: dict[str, bytes]


@dataclass(frozen=True, slots=True)
class _Entry:
    path: str
    # Why this cannot be a file of a skill, or None for an ordinary file.
    problem: str | None
    open: Callable[[], IO[bytes]]


def text_of(content: bytes) -> str | None:
    """The file as text, or None when it is not text."""
    try:
        text = content.decode()
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


@contextmanager
def _readable() -> Iterator[None]:
    """Turns every way a damaged archive can fail into one sentence."""
    try:
        yield
    except SkillProblem:
        raise
    except (
        zipfile.BadZipFile,
        tarfile.TarError,
        zlib.error,
        EOFError,
        OSError,
        ValueError,
        RuntimeError,
    ) as error:
        raise SkillProblem(_UNREADABLE) from error


def _safe(path: str) -> str:
    """The path without a leading ./, or a refusal. Nothing else is repaired."""
    if (
        path.startswith("/")
        or "\\" in path
        or path[1:2] == ":"
        or len(path) > _MAX_PATH
        or any(unicodedata.category(c).startswith("C") for c in path)
    ):
        raise SkillProblem(_UNSAFE_PATH)
    parts = path.removesuffix("/").split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if any(part in {"", ".", ".."} for part in parts):
        raise SkillProblem(_UNSAFE_PATH)
    return "/".join(parts)


def _zip_problem(info: zipfile.ZipInfo) -> str | None:
    if stat.S_IFMT(info.external_attr >> 16) not in {0, stat.S_IFREG}:
        return _LINK
    if info.flag_bits & 0x1:
        return "is locked with a password"
    if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
        return "is packed in a way that cannot be read"
    return None


def _zip(content: bytes) -> tuple[list[_Entry], str | None]:
    # Every listed file has this mark, so a crowded list is refused before it is read.
    if content.count(_ZIP_LISTED) > _MAX_ENTRIES:
        raise SkillProblem(_CROWDED)
    packed = zipfile.ZipFile(io.BytesIO(content))
    entries = []
    for info in packed.infolist():
        path = _safe(info.orig_filename)
        if path and not info.is_dir():
            entries.append(
                _Entry(path, _zip_problem(info), lambda info=info: packed.open(info))  # type: ignore[misc]  # mypy cannot infer a lambda's default.
            )
    # git archive writes the commit it packed as the archive's comment.
    comment = packed.comment.decode("ascii", "replace")
    commit = len(comment) in {40, 64} and set(comment) <= set("0123456789abcdef")
    return entries, comment if commit else None


class _Unpacked(io.RawIOBase):
    """The unpacked stream of a .tar.gz, which ends in a refusal and never in full memory."""

    def __init__(self, content: bytes, limits: ImportLimits) -> None:
        self._source = gzip.GzipFile(fileobj=io.BytesIO(content))
        self._limits = limits
        # A tar names each file in a block of its own and pads it, so it is longer than its files.
        self._left = 2 * limits.bytes + (1 << 20)

    def read(self, size: int = -1) -> bytes:
        found = self._source.read(size if 0 <= size <= self._left else self._left + 1)
        self._left -= len(found)
        if self._left < 0:
            raise self._limits.too_large("This archive is larger once unpacked")
        return found


def _tar(content: bytes, limits: ImportLimits) -> list[_Entry]:
    """A tar has no list of its files, so all of them are read once, within the limit."""
    entries: list[_Entry] = []
    left = limits.bytes
    with tarfile.open(fileobj=_Unpacked(content, limits), mode="r|") as packed:
        for info in packed:
            path = _safe(info.name)
            if not path or info.isdir():
                continue
            if len(entries) == _MAX_ENTRIES:
                raise SkillProblem(_CROWDED)
            left -= info.size if info.isreg() else 0
            if left < 0:
                raise limits.too_large("This archive is larger once unpacked")
            source = packed.extractfile(info) if info.isreg() else None
            entries.append(
                _Entry(path, None if source else _LINK, _held(source.read() if source else b""))
            )
    return entries


def _held(content: bytes) -> Callable[[], IO[bytes]]:
    return lambda: io.BytesIO(content)


def _without_top(entries: list[_Entry]) -> list[_Entry]:
    """Without the one folder that a host, or a person, packs everything in."""
    tops = {entry.path.split("/", 1)[0] for entry in entries}
    if len(tops) != 1 or any("/" not in entry.path for entry in entries):
        return entries
    return [_Entry(e.path.split("/", 1)[1], e.problem, e.open) for e in entries]


class Packed:
    """The skills in one archive, or one SKILL.md. Everything read out of it draws on one limit."""

    def __init__(self, content: bytes, limits: ImportLimits) -> None:
        if len(content) > limits.bytes:
            raise limits.too_large("This is larger")
        self._limits = limits
        self._left = limits.bytes
        self.commit: str | None = None
        with _readable():
            if content.startswith(_ZIP):
                entries, self.commit = _zip(content)
            elif content.startswith(_GZIP):
                entries = _tar(content, limits)
            else:
                entries = [_Entry(f"skill/{FILE_NAME}", None, _held(content))]
        self._entries = _without_top(entries)

    def folders(self, below: str = "") -> list[str]:
        """Each folder with a SKILL.md, at or under ``below``, that is not inside another skill."""
        prefix = f"{below}/" if below else ""
        found = sorted(
            (
                entry.path.removesuffix(FILE_NAME)
                for entry in self._entries
                if entry.path.startswith(prefix) and entry.path.split("/")[-1] == FILE_NAME
            ),
            key=len,
        )
        roots: list[str] = []
        for folder in found:
            if not folder.startswith(tuple(roots)):
                roots.append(folder)
        return sorted(root.removesuffix("/") for root in roots)

    def document(self, folder: str) -> str:
        """The SKILL.md of this folder, exactly as it was packed."""
        name = f"{folder}/{FILE_NAME}" if folder else FILE_NAME
        entry = next((entry for entry in self._entries if entry.path == name), None)
        if entry is None:
            raise SkillProblem(NOT_A_SKILL)
        text = text_of(self._read(FILE_NAME, entry))
        if text is None:
            raise SkillProblem("This SKILL.md is not UTF-8 text.")
        return text

    def folder(self, folder: str) -> SkillFolder:
        document = self.document(folder)
        prefix = f"{folder}/" if folder else ""
        inside = [
            (entry.path.removeprefix(prefix), entry)
            for entry in self._entries
            if entry.path.startswith(prefix)
        ]
        if self._limits.files != UNLIMITED and len(inside) > self._limits.files:
            raise SkillProblem(
                f"This skill has {len(inside):,} files. "
                f"This server lets a skill have at most {self._limits.files:,}."
            )
        _check_apart([path for path, _ in inside])
        others = {
            path: self._read(path, e)
            for path, e in sorted(inside, key=lambda i: i[0])
            if path != FILE_NAME
        }
        return SkillFolder(folder, document, others)

    def _read(self, path: str, entry: _Entry) -> bytes:
        if entry.problem:
            raise SkillProblem(f"{path} {entry.problem}, so this skill cannot be imported.")
        found = bytearray()
        with _readable(), entry.open() as source:
            while chunk := source.read(_CHUNK):
                self._left -= len(chunk)
                if self._left < 0:
                    raise self._limits.too_large("This skill is larger once unpacked")
                found += chunk
        return bytes(found)


def _check_apart(paths: list[str]) -> None:
    """Refuses two paths that one computer keeps apart and another writes over each other."""
    files: set[str] = set()
    folders: set[str] = set()
    for path in paths:
        parts = unicodedata.normalize("NFC", path).casefold().split("/")
        above = {"/".join(parts[:n]) for n in range(1, len(parts))}
        if (name := "/".join(parts)) in files | folders or above & files:
            raise SkillProblem(f"This skill has two files with the same name: {path}.")
        files.add(name)
        folders |= above
