"""What every file store must do, ported from
tests/Drover.Adapters.Conformance/Files/FileStoreConformance.cs.

The store is the one tenancy path that is not a table row, so most of this suite is about keys: a
key of another space, and anything that is not a key at all, is refused before anything is read,
written or removed.

Differences from the .NET protocol, so a reader can map one to the other:

- Content arrives as an async iterator of byte pieces, not a ``Stream``, so a store cannot read it
  synchronously at all; ``Saving_reads_content_asynchronously_without_calling_synchronous_Read``
  still runs, with content that yields to the loop between pieces.
- A refusal is ``refused`` (the store's error type, given by the rig), where .NET throws
  ``ArgumentException``. A cut-off upload raises ``OSError``, where .NET throws ``IOException``.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

import pytest

from drover.files.storage import storage_key


class FileStore(Protocol):
    async def save(self, space: UUID, key: str, content: AsyncIterator[bytes]) -> None: ...

    async def open(self, space: UUID, key: str) -> bytes | None: ...

    async def delete(self, space: UUID, key: str) -> None: ...


@dataclass(frozen=True, slots=True)
class StoreUnderTest:
    store: FileStore
    refused: type[BaseException]
    unavailable: type[BaseException] | None
    """The store's own "storage is unavailable" error, which a cut-off upload must not be."""


type CreateStore = Callable[[], StoreUnderTest]

SPACE = uuid4()


def not_keys() -> list[str]:
    """Keys that are not keys: ways out of a folder, other separators, other spellings of an id."""
    space = SPACE.hex
    file = uuid4().hex
    return [
        "",
        "..",
        f"../{file}",
        f"{space}/../{file}",
        f"{space}/..",
        f"{space}/./{file}",
        f"/{space}/{file}",
        "/etc/passwd",
        f"{space}\\{file}",
        f"{space}/{file}/x",
        f"{space}/{file}.png",
        f"{space}/{file}\0",
        f"{space}//{file}",
        f"{space}/{file.upper()}",
        f"{space.upper()}/{file}",
        f"{space}/%2e%2e%2f{file[6:]}",
        f"{SPACE}/{file}",
        f"{space}/{uuid4()}",
        f"{space}",
        f"{space}/",
        f"C:\\{space}\\{file}",
    ]


def _new_key(space: UUID) -> str:
    return storage_key(space, uuid4())


async def _pieces(content: bytes, size: int = 64 * 1024) -> AsyncIterator[bytes]:
    for start in range(0, len(content), size):
        await asyncio.sleep(0)
        yield content[start : start + size]


async def _cut_off(content: bytes) -> AsyncIterator[bytes]:
    """Gives some of its bytes, then fails, as an upload cut off by the network does."""
    yield content[:1000]
    raise OSError("The upload was cut off.")


async def _read(under_test: StoreUnderTest, space: UUID, key: str) -> bytes:
    content = await under_test.store.open(space, key)
    if content is None:
        raise FileNotFoundError(key)
    return content


async def what_was_saved_opens_byte_for_byte(create: CreateStore) -> None:
    under_test = create()
    key = _new_key(SPACE)
    content = secrets.token_bytes(300_000)

    await under_test.store.save(SPACE, key, _pieces(content))

    assert await _read(under_test, SPACE, key) == content


async def opening_a_key_with_nothing_under_it_is_null(create: CreateStore) -> None:
    under_test = create()

    assert await under_test.store.open(SPACE, _new_key(SPACE)) is None


async def saving_again_replaces_the_content(create: CreateStore) -> None:
    under_test = create()
    key = _new_key(SPACE)
    await under_test.store.save(SPACE, key, _pieces(secrets.token_bytes(1000)))
    second = secrets.token_bytes(10)

    await under_test.store.save(SPACE, key, _pieces(second))

    assert await _read(under_test, SPACE, key) == second


async def delete_removes_the_content_and_deleting_again_is_not_an_error(
    create: CreateStore,
) -> None:
    under_test = create()
    key = _new_key(SPACE)
    await under_test.store.save(SPACE, key, _pieces(secrets.token_bytes(10)))

    await under_test.store.delete(SPACE, key)
    await under_test.store.delete(SPACE, key)

    assert await under_test.store.open(SPACE, key) is None


async def a_save_that_fails_part_way_leaves_nothing_behind(create: CreateStore) -> None:
    under_test = create()
    key = _new_key(SPACE)

    with pytest.raises(OSError) as failure:
        await under_test.store.save(SPACE, key, _cut_off(secrets.token_bytes(100_000)))

    if under_test.unavailable is not None:
        assert not isinstance(failure.value, under_test.unavailable)
    assert await under_test.store.open(SPACE, key) is None


async def another_spaces_key_is_refused_even_when_its_file_exists(create: CreateStore) -> None:
    under_test = create()
    other = uuid4()
    theirs = _new_key(other)
    await under_test.store.save(other, theirs, _pieces(secrets.token_bytes(10)))

    with pytest.raises(under_test.refused):
        await under_test.store.open(SPACE, theirs)
    with pytest.raises(under_test.refused):
        await under_test.store.save(SPACE, theirs, _pieces(secrets.token_bytes(10)))
    with pytest.raises(under_test.refused):
        await under_test.store.delete(SPACE, theirs)

    # A refused call changes nothing.
    assert len(await _read(under_test, other, theirs)) == 10


async def the_same_file_id_in_two_spaces_names_two_files(create: CreateStore) -> None:
    under_test = create()
    other = uuid4()
    file = uuid4()

    await under_test.store.save(SPACE, storage_key(SPACE, file), _pieces(bytes([1, 2, 3])))
    await under_test.store.save(other, storage_key(other, file), _pieces(bytes([9])))

    assert await _read(under_test, SPACE, storage_key(SPACE, file)) == bytes([1, 2, 3])


def something_that_is_not_a_key_is_refused_by_every_operation(
    not_key: str,
) -> Callable[[CreateStore], Awaitable[None]]:
    async def check(create: CreateStore) -> None:
        under_test = create()

        with pytest.raises(under_test.refused):
            await under_test.store.open(SPACE, not_key)
        with pytest.raises(under_test.refused):
            await under_test.store.save(SPACE, not_key, _pieces(bytes([1])))
        with pytest.raises(under_test.refused):
            await under_test.store.delete(SPACE, not_key)

    return check


async def saving_reads_content_asynchronously_without_calling_synchronous_read(
    create: CreateStore,
) -> None:
    under_test = create()
    key = _new_key(SPACE)
    content = secrets.token_bytes(128 * 1024)

    await under_test.store.save(SPACE, key, _pieces(content, 4096))

    assert await _read(under_test, SPACE, key) == content


CHECKS: dict[str, Callable[[CreateStore], Awaitable[None]]] = {
    "What_was_saved_opens_byte_for_byte": what_was_saved_opens_byte_for_byte,
    "Opening_a_key_with_nothing_under_it_is_null": opening_a_key_with_nothing_under_it_is_null,
    "Saving_again_replaces_the_content": saving_again_replaces_the_content,
    "Delete_removes_the_content_and_deleting_again_is_not_an_error": (
        delete_removes_the_content_and_deleting_again_is_not_an_error
    ),
    "A_save_that_fails_part_way_leaves_nothing_behind": (
        a_save_that_fails_part_way_leaves_nothing_behind
    ),
    "Another_spaces_key_is_refused_even_when_its_file_exists": (
        another_spaces_key_is_refused_even_when_its_file_exists
    ),
    "The_same_file_id_in_two_spaces_names_two_files": (
        the_same_file_id_in_two_spaces_names_two_files
    ),
    **{
        f"Something_that_is_not_a_key_is_refused_by_every_operation[{index}]": (
            something_that_is_not_a_key_is_refused_by_every_operation(not_key)
        )
        for index, not_key in enumerate(not_keys())
    },
    "Saving_reads_content_asynchronously_without_calling_synchronous_Read": (
        saving_reads_content_asynchronously_without_calling_synchronous_read
    ),
}
