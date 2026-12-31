"""Every Python file store through the one file store suite (file_store_suite.py).

Ports LocalFileStoreTests.cs: the local-disk store, each test in a folder of its own. A new store
joins by adding a rig.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID

import pytest

pytest.register_assert_rewrite("file_store_suite")

from file_store_suite import CHECKS, StoreUnderTest

from drover.files.storage import UnsafeStorageError
from drover.files.store import EncryptedAdapter, LocalAdapter, StorageAdapter
from drover.vault import Vault

_LIMIT = 16 * 1024 * 1024


class AdapterUnderTest:
    def __init__(self, files: StorageAdapter) -> None:
        self.files = files

    async def save(self, space: UUID, key: str, content: AsyncIterator[bytes]) -> None:
        await self.files.save(space, key, content, _LIMIT)

    async def open(self, space: UUID, key: str) -> bytes | None:
        async with self.files.open(space, key, _LIMIT) as path:
            return None if path is None else await asyncio.to_thread(path.read_bytes)

    async def delete(self, space: UUID, key: str) -> None:
        await self.files.delete(space, key)


def local(root: Path) -> StoreUnderTest:
    # The Python store has no error of its own for unavailable storage.
    return StoreUnderTest(AdapterUnderTest(LocalAdapter(root / "files")), UnsafeStorageError, None)


class OfflineObjects:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, key: str, path: Path) -> None:
        self.objects[key] = await asyncio.to_thread(path.read_bytes)

    async def get(self, key: str, path: Path, limit: int) -> bool:
        if key not in self.objects:
            return False
        assert len(self.objects[key]) <= limit
        await asyncio.to_thread(path.write_bytes, self.objects[key])
        return True

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


def encrypted(root: Path) -> StoreUnderTest:
    adapter = EncryptedAdapter(OfflineObjects(), Vault([secrets.token_bytes(32)]))
    return StoreUnderTest(AdapterUnderTest(adapter), UnsafeStorageError, None)


ADAPTERS: dict[str, Callable[[Path], StoreUnderTest]] = {"local": local, "encrypted": encrypted}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_file_store_suite(adapter: str, check: str, tmp_path: Path) -> None:
    await CHECKS[check](lambda: ADAPTERS[adapter](tmp_path))
