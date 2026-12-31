from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from secrets import token_bytes, token_hex
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from test_files_postgres import _seed

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.cleanup import UploadCleanup
from drover.files.destinations import Destinations
from drover.files.remote import RemoteConfig
from drover.files.service import Files
from drover.files.settings import FileSettings
from drover.files.storage import FileTooLargeError, UnsafeStorageError, storage_key
from drover.files.store import FileStore
from drover.vault import Vault


async def _chunks(content: bytes) -> AsyncIterator[bytes]:
    yield content


async def test_original_destination_and_private_content_survive_switch_and_rotation(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([token_bytes(32)])
    settings = FileSettings(tmp_path, storage_vault=vault)
    choices = Destinations(app_pool, vault, space, owner.user_id, tmp_path)
    local = RemoteConfig(kind="local")
    remote = RemoteConfig(
        kind="s3",
        bucket="uploads",
        region="us-east-1",
        access_key=token_hex(10),
        secret=token_hex(20),
    )
    objects: dict[str, bytes] = {}
    used: list[str] = []

    offline = False
    delayed: dict[str, bytes] = {}
    late = False

    class Bucket:
        def __init__(self, config: RemoteConfig) -> None:
            used.append(config.secret)

        async def put(self, key: str, path: Path) -> None:
            if late:
                delayed[key] = await asyncio.to_thread(path.read_bytes)
                raise TimeoutError
            objects[key] = await asyncio.to_thread(path.read_bytes)
            if offline:
                raise OSError

        async def get(self, key: str, path: Path, limit: int) -> bool:
            if key not in objects:
                return False
            assert len(objects[key]) <= limit
            await asyncio.to_thread(path.write_bytes, objects[key])
            return True

        async def delete(self, key: str) -> None:
            if offline:
                raise OSError
            objects.pop(key, None)

    monkeypatch.setattr("drover.files.destinations.RemoteFiles", Bucket)
    monkeypatch.setattr("drover.files.store.RemoteFiles", Bucket)
    store = FileStore(app_pool, settings)
    old = storage_key(space, uuid4())
    await store.save(space, old, _chunks(b"old"), 3)
    assert (tmp_path / space.hex).stat().st_mode & 0o777 == 0o700
    assert (tmp_path / old).stat().st_mode & 0o777 == 0o600
    await choices.select(remote)
    assert not objects
    async with store.open(space, old, 3) as path:
        assert path and path.read_bytes() == b"old"

    thread = uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,sys.everyone(),$3,$4,'chat')""",
        thread,
        space,
        bot,
        owner.user_id,
    )
    files = Files(app_pool, settings, space, owner.user_id)
    content = b"only my draft"
    draft = (await files.upload_thread(thread, "personal.txt", _chunks(content), len(content))).file
    assert draft
    key = draft.storage_key
    assert content not in objects[key] and not (tmp_path / key).exists()
    assert await Files(app_pool, settings, space, member.user_id).find(draft.id) is None
    async with TenantScope(app_pool.raw_pool, TenantContext(space, member.user_id)).begin() as work:
        assert not await work.connection.fetchval("SELECT true FROM files WHERE id=$1", draft.id)
    rotated = replace(remote, secret=token_hex(20))
    await choices.select(rotated)
    await choices.select(local)
    assert await files.read_bounded(draft, len(content)) == content
    assert used[-1] == rotated.secret
    with pytest.raises(UnsafeStorageError):
        await store.delete(uuid4(), key)
    original = objects[key]
    objects[key] = original[:-1] + bytes([original[-1] ^ 1])
    with pytest.raises(OSError):
        await files.read_bounded(draft, len(content))
    objects[key] = original
    assert await files.remove_pending(draft.id)
    assert not objects
    await choices.select(remote)
    with pytest.raises(FileTooLargeError):
        await store.save(space, storage_key(space, uuid4()), _chunks(content), 1)
    assert not await database.fetchval("SELECT true FROM file_locations WHERE space_id=$1", space)

    expired = uuid4()
    saved = await store.save(space, storage_key(space, expired), _chunks(content), len(content))
    await database.execute("UPDATE file_locations SET cleanup_after=now() WHERE space_id=$1", space)
    await UploadCleanup(app_pool, settings).sweep()
    assert not objects
    async with files.scope.begin() as work:
        with pytest.raises(OSError, match="expired"):
            await store.keep(work, expired, saved)

    offline = True
    abandoned = storage_key(space, uuid4())
    with pytest.raises(OSError):
        await store.save(space, abandoned, _chunks(content), len(content))
    assert abandoned in objects
    offline = False
    await database.execute("UPDATE file_locations SET cleanup_after=now() WHERE space_id=$1", space)
    await UploadCleanup(app_pool, settings).sweep()
    assert abandoned not in objects

    late = True
    delayed_key = storage_key(space, uuid4())
    with pytest.raises(TimeoutError):
        await store.save(space, delayed_key, _chunks(content), len(content))
    assert not objects
    objects.update(delayed)
    await database.execute("UPDATE file_locations SET cleanup_after=now() WHERE space_id=$1", space)
    await UploadCleanup(app_pool, settings).sweep()
    assert not objects
    assert not await database.fetchval("SELECT true FROM file_locations WHERE space_id=$1", space)


def test_legacy_mount_and_explicit_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("Files__Root", raising=False)
    legacy = tmp_path / "legacy"
    monkeypatch.setattr("drover.files.settings._LEGACY_ROOT", legacy)
    assert FileSettings.from_environment().root == Path("/data")
    legacy.mkdir()
    assert FileSettings.from_environment().root == legacy
    monkeypatch.setenv("Files__Root", str(tmp_path))
    assert FileSettings.from_environment().root == tmp_path
