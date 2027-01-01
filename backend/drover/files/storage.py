"""Private, atomic local file storage."""

import asyncio
import hashlib
import os
import re
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from drover.files.inspection import HEAD_BYTES

_KEY = re.compile(r"^[0-9a-f]{32}/[0-9a-f]{32}$", re.ASCII)
# Request bodies arrive in pieces of about 64 KiB. One worker-thread hop per piece cost as
# much as the hashing and writing together, so pieces are written a batch at a time.
_WRITE_BYTES = 1024 * 1024


class FileTooLargeError(Exception):
    pass


class UnsafeStorageError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class SavedFile:
    size: int
    sha256: str
    head: bytes
    remote: bool = False


def storage_key(space: UUID, file: UUID) -> str:
    return f"{space.hex}/{file.hex}"


def file_id(space: UUID, key: str) -> UUID:
    if _KEY.fullmatch(key) is None or not key.startswith(f"{space.hex}/"):
        raise UnsafeStorageError("The storage key does not belong to this space.")
    return UUID(hex=key[33:])


class LocalFiles:
    def __init__(self, root: Path) -> None:
        self.root = root.absolute()

    def _path(self, space: UUID, key: str) -> Path:
        file_id(space, key)
        if self.root.is_symlink() or (self.root / space.hex).is_symlink():
            raise UnsafeStorageError("Unsafe file directory.")
        return self.root / space.hex / key[33:]

    def _prepare_folder(self, space: UUID) -> Path:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise UnsafeStorageError("The file root must not be a symbolic link.")
        os.chmod(self.root, 0o700)
        folder = self.root / space.hex
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.resolve() != (self.root.resolve() / space.hex):
            raise UnsafeStorageError("The space file folder is unsafe.")
        os.chmod(folder, 0o700)
        return folder

    async def save(
        self,
        space: UUID,
        key: str,
        chunks: AsyncIterator[bytes],
        limit: int,
    ) -> SavedFile:
        target = self._path(space, key)
        folder = self._prepare_folder(space)
        temporary = folder / f".{secrets.token_hex(16)}.partial"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600)
        total = 0
        digest = hashlib.sha256()
        head = bytearray()
        waiting: list[bytes] = []
        waiting_bytes = 0
        try:
            async for chunk in chunks:
                if not chunk:
                    continue
                total += len(chunk)
                if total > limit:
                    raise FileTooLargeError
                digest.update(chunk)
                if len(head) < HEAD_BYTES:
                    head.extend(chunk[: HEAD_BYTES - len(head)])
                waiting.append(chunk)
                waiting_bytes += len(chunk)
                if waiting_bytes >= _WRITE_BYTES:
                    await asyncio.to_thread(_write_all, descriptor, waiting)
                    waiting, waiting_bytes = [], 0
            await asyncio.to_thread(_write_and_sync, descriptor, waiting)
            os.close(descriptor)
            descriptor = -1
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            return SavedFile(total, digest.hexdigest(), bytes(head))
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            temporary.unlink(missing_ok=True)

    def path(self, space: UUID, key: str) -> Path | None:
        path = self._path(space, key)
        if path.is_symlink() or not path.is_file():
            return None
        return path

    def delete(self, space: UUID, key: str) -> None:
        path = self._path(space, key)
        if path.is_symlink():
            raise UnsafeStorageError("Stored content must not be a symbolic link.")
        path.unlink(missing_ok=True)


def _write_all(descriptor: int, pieces: list[bytes]) -> None:
    for content in pieces:
        view = memoryview(content)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("The file store stopped accepting bytes.")
            view = view[written:]


def _write_and_sync(descriptor: int, pieces: list[bytes]) -> None:
    _write_all(descriptor, pieces)
    os.fsync(descriptor)
