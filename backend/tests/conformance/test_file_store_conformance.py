"""Every Python file store through the one file store suite (file_store_suite.py).

Ports LocalFileStoreTests.cs: the local-disk store, each test in a folder of its own. A new store
joins by adding a rig.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID

import pytest

pytest.register_assert_rewrite("file_store_suite")

from file_store_suite import CHECKS, StoreUnderTest

from drover.files.storage import LocalFiles, UnsafeStorageError

_LIMIT = 16 * 1024 * 1024


class LocalFilesUnderTest:
    """LocalFiles in the suite's shape: ``open`` reads what ``path`` names."""

    def __init__(self, root: Path) -> None:
        self.files = LocalFiles(root)

    async def save(self, space: UUID, key: str, content: AsyncIterator[bytes]) -> None:
        await self.files.save(space, key, content, _LIMIT)

    async def open(self, space: UUID, key: str) -> bytes | None:
        path = self.files.path(space, key)
        return None if path is None else await asyncio.to_thread(path.read_bytes)

    async def delete(self, space: UUID, key: str) -> None:
        self.files.delete(space, key)


def local(root: Path) -> StoreUnderTest:
    # The Python store has no error of its own for unavailable storage.
    return StoreUnderTest(LocalFilesUnderTest(root / "files"), UnsafeStorageError, None)


ADAPTERS: dict[str, Callable[[Path], StoreUnderTest]] = {"local": local}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_file_store_suite(adapter: str, check: str, tmp_path: Path) -> None:
    await CHECKS[check](lambda: ADAPTERS[adapter](tmp_path))
