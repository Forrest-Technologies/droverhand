"""Packs a skill folder the ways a person or a host packs one."""

import io
import stat
import tarfile
import zipfile
from collections.abc import Mapping

DOCUMENT = "---\nname: export-report\ndescription: Export the report.\n---\n\nRun the export.\n"
SCRIPT = b"#!/usr/bin/env python3\nprint('exported')\n"
FILES = {"SKILL.md": DOCUMENT.encode(), "scripts/export.py": SCRIPT, "assets/logo.bin": b"\x00\xff"}
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def zipped(files: Mapping[str, bytes], *, top: str = "", commit: str = "") -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as folder:
        for path, content in files.items():
            entry = zipfile.ZipInfo("placeholder")
            # Set after, because the name given above has its backslashes turned on Windows.
            entry.filename = top + path
            entry.compress_type = zipfile.ZIP_DEFLATED
            folder.writestr(entry, content)
        folder.comment = commit.encode()
    return packed.getvalue()


def zipped_link(path: str, target: str) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as folder:
        folder.writestr("SKILL.md", DOCUMENT)
        link = zipfile.ZipInfo(path)
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        folder.writestr(link, target)
    return packed.getvalue()


def tarred(files: Mapping[str, bytes], *, top: str = "") -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as folder:
        for path, content in files.items():
            entry = tarfile.TarInfo(top + path)
            entry.size = len(content)
            folder.addfile(entry, io.BytesIO(content))
    return packed.getvalue()


def tarred_kind(path: str, kind: bytes, target: str = "") -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as folder:
        document = tarfile.TarInfo("SKILL.md")
        document.size = len(DOCUMENT)
        folder.addfile(document, io.BytesIO(DOCUMENT.encode()))
        entry = tarfile.TarInfo(path)
        entry.type = kind
        entry.linkname = target
        folder.addfile(entry)
    return packed.getvalue()


def tarred_header(size: int) -> bytes:
    """A small archive whose one header unpacks to this many bytes and names no file."""
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as folder:
        entry = tarfile.TarInfo("header")
        entry.type = tarfile.XHDTYPE
        entry.size = size
        folder.addfile(entry, io.BytesIO(bytes(size)))
    return packed.getvalue()
