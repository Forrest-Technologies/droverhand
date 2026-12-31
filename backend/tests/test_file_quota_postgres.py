"""A space's file allowance is held before bytes are written, as the previous server held it.

Ported from the previous server's AttachedFileTests, ProjectFileTests, FileLimitApiTests and
ProjectFileApiTests: a conversation upload is refused, or cut off, at the room the space has
left, and a project upload holds its bytes in file_byte_reservations while they arrive.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.files import service as file_service
from drover.files.service import Files
from drover.files.storage import SavedFile
from drover.files.store import FileStore

_MEGABYTE = 1024 * 1024
_FULL = "This space keeps at most 1 MB of files, and this one would take it past that."


class _World:
    def __init__(
        self,
        database: asyncpg.Connection[Any],
        pool: DatabasePool,
        settings: FileSettings,
        owner: Identity,
        space: UUID,
        thread: UUID,
        project: UUID,
        client: httpx.AsyncClient,
    ) -> None:
        self.database = database
        self.pool = pool
        self.settings = settings
        self.owner = owner
        self.space = space
        self.thread = thread
        self.project = project
        self.client = client

    def files(self) -> Files:
        return Files(self.pool, self.settings, self.space, self.owner.user_id)

    async def stored(self) -> int:
        return int(
            await self.database.fetchval(
                "SELECT stored_file_bytes FROM spaces WHERE id=$1", self.space
            )
        )

    async def holds(self) -> int:
        return int(await self.database.fetchval("SELECT count(*) FROM file_byte_reservations"))

    async def rows(self) -> int:
        return int(await self.database.fetchval("SELECT count(*) FROM files"))

    def on_disk(self) -> int:
        folder = self.settings.root / self.space.hex
        return len(list(folder.iterdir())) if folder.is_dir() else 0


async def _world(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    *,
    megabytes: int = 1,
    max_file_bytes: int | None = None,
) -> _World:
    owner = await Accounts(pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Files','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Files','files','','',$3,'text','private','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    settings = FileSettings(
        tmp_path / "stored",
        max_file_bytes=max_file_bytes or megabytes * _MEGABYTE,
        max_space_bytes=megabytes * _MEGABYTE,
    )
    tickets = Tickets([Fernet.generate_key()])
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(pool, tickets, file_settings=settings)),
        base_url="https://app.example.test",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    )
    prefix = f"/api/spaces/{space}"
    thread = (await client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
    project = await client.post(
        f"{prefix}/projects",
        json={"name": "Quota", "description": "", "instructions": "", "botIds": []},
    )
    assert project.status_code == 201
    # The tests arrange holds as the owner would: the table takes changes from admins only.
    await database.execute(
        "SELECT set_config('drover.space_id',$1,false), set_config('drover.user_id',$2,false)",
        str(space),
        str(owner.user_id),
    )
    return _World(
        database, pool, settings, owner, space, UUID(thread), UUID(project.json()["id"]), client
    )


async def _body(content: bytes, piece: int = 64 * 1024) -> AsyncIterator[bytes]:
    for start in range(0, len(content), piece):
        yield content[start : start + piece]


class _GatedStore(FileStore):
    """Holds the first save open after its bytes arrived, and counts the saves that began."""

    def __init__(self, pool: DatabasePool, settings: FileSettings) -> None:
        super().__init__(pool, settings)
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.saves = 0
        self.finished = 0

    async def save(
        self, space: UUID, key: str, chunks: AsyncIterator[bytes], limit: int
    ) -> SavedFile:
        self.saves += 1
        first = self.saves == 1
        if first:
            self.entered.set()
            await self.release.wait()
        saved = await super().save(space, key, chunks, limit)
        self.finished += 1
        return saved


def _gated(world: _World) -> tuple[Files, _GatedStore]:
    files = world.files()
    gate = _GatedStore(world.pool, world.settings)
    files.store = gate
    return files, gate


async def test_a_conversation_file_past_the_space_allowance_is_refused_before_it_is_stored(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """AttachedFileTests.A_file_that_would_take_the_space_past_MaxSpaceFileMegabytes..."""
    world = await _world(tmp_path, database, app_pool)
    half = b"h" * (600 * 1024)
    files, gate = _gated(world)
    gate.release.set()

    first = await files.upload_thread(world.thread, "one.txt", _body(half), len(half))
    declared = await files.upload_thread(world.thread, "two.txt", _body(half), len(half))
    streamed = await files.upload_thread(world.thread, "two.txt", _body(half), None)

    assert first.file is not None
    assert declared.problem == "space_full"
    # The declared one was refused before a byte moved.
    assert gate.saves == 2
    # A body with no declared length is cut off at the space's room.
    assert streamed.problem == "space_full"
    assert gate.finished == 1
    assert world.on_disk() == 1 and await world.rows() == 1
    assert await world.stored() == len(half)

    # A conversation the person cannot see takes nothing, and none of its body is read.
    read = 0

    async def watched() -> AsyncIterator[bytes]:
        nonlocal read
        read += 1
        yield b"x"

    missing = await files.upload_thread(uuid4(), "x.txt", watched(), 1)
    assert missing.problem == "not_found" and read == 0


async def test_the_refusal_names_the_limit(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """FileLimitApiTests and ProjectFileApiTests: 422, the sentence, and the refusal's name."""
    world = await _world(tmp_path, database, app_pool, max_file_bytes=600 * 1024)
    prefix = f"/api/spaces/{world.space}"
    half = b"q" * (600 * 1024)
    client = world.client
    thread = f"{prefix}/threads/{world.thread}/files?name=a.txt"
    assert (await client.post(thread, content=half)).status_code == 201
    # The conversation's second file and a project's first both find the space without room.
    for path in (thread, f"{prefix}/projects/{world.project}/files?name=a.txt"):
        refused = await client.post(path, content=half)
        assert refused.status_code == 422
        assert refused.headers["content-type"] == "application/problem+json"
        assert refused.json() == {
            "type": "https://tools.ietf.org/html/rfc4918#section-11.2",
            "title": _FULL,
            "status": 422,
            "refusal": "space_full",
        }
    await client.aclose()
    assert await world.stored() == len(half) and world.on_disk() == 1
    assert await world.holds() == 0


async def test_overlapping_project_uploads_hold_the_same_allowance_before_either_writes(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """ProjectFileTests.Overlapping_project_uploads_reserve_the_same_quota_before_either_writes."""
    world = await _world(tmp_path, database, app_pool)
    payload = b"p" * 1000
    await database.execute(
        "UPDATE spaces SET stored_file_bytes=$2 WHERE id=$1", world.space, _MEGABYTE - len(payload)
    )
    files, gate = _gated(world)

    first = asyncio.create_task(
        files.upload_project(world.project, "one.bin", _body(payload), len(payload))
    )
    await asyncio.wait_for(gate.entered.wait(), 15)
    assert await world.holds() == 1 and await world.stored() == _MEGABYTE
    # The second is refused before it writes, while the first still holds the room.
    second = await asyncio.wait_for(
        files.upload_project(world.project, "two.bin", _body(payload), len(payload)), 15
    )
    assert second.problem == "space_full"
    assert gate.saves == 1

    gate.release.set()
    kept = await first
    assert kept.file is not None and kept.file.size == len(payload)
    assert gate.saves == 1
    assert await world.stored() == _MEGABYTE
    assert await world.holds() == 0
    assert await world.rows() == 1


async def test_cancelling_a_project_upload_gives_back_its_hold(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """ProjectFileTests.Cancelling_a_project_upload_after_reservation_commits_releases_..."""
    world = await _world(tmp_path, database, app_pool)
    whole = b"c" * _MEGABYTE
    files, gate = _gated(world)

    upload = asyncio.create_task(
        files.upload_project(world.project, "aborted.bin", _body(whole), len(whole))
    )
    await asyncio.wait_for(gate.entered.wait(), 15)
    assert await world.holds() == 1 and await world.stored() == _MEGABYTE
    upload.cancel()
    with pytest.raises(asyncio.CancelledError):
        await upload

    assert await world.holds() == 0
    assert await world.rows() == 0
    assert await world.stored() == 0
    assert world.on_disk() == 0
    retry = await world.files().upload_project(world.project, "after.bin", _body(whole), _MEGABYTE)
    assert retry.file is not None


async def test_an_abandoned_hold_is_reclaimed_by_a_later_upload(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """ProjectFileTests.An_abandoned_reservation_past_hold_lifetime_is_reclaimed_by_a_later_upload."""
    world = await _world(tmp_path, database, app_pool)
    abandoned = uuid4()
    await database.execute(
        "INSERT INTO file_byte_reservations(id,space_id,bytes) VALUES($1,$2,$3)",
        abandoned,
        world.space,
        _MEGABYTE,
    )
    await database.execute(
        "UPDATE spaces SET stored_file_bytes=$2 WHERE id=$1", world.space, _MEGABYTE
    )
    # What an abandoned upload left in the store goes with its hold.
    staged = world.settings.root / world.space.hex / abandoned.hex
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(b"left behind")
    files = world.files()

    fresh = await files.upload_project(world.project, "blocked.bin", _body(b"b" * 1024), 1024)
    assert fresh.problem == "space_full"
    assert staged.exists()

    await database.execute(
        "UPDATE file_byte_reservations SET created_at=now()-interval '16 minutes'"
    )
    whole = b"r" * _MEGABYTE
    reclaimed = await files.upload_project(world.project, "reclaimed.bin", _body(whole), _MEGABYTE)
    assert reclaimed.file is not None
    assert not staged.exists()
    assert await world.holds() == 0
    assert await world.stored() == _MEGABYTE

    # A member's conversation upload neither waits for nor clears an admin's expired hold
    # (A_member_can_attach_a_file_while_an_expired_project_reservation_awaits_admin_cleanup).
    await database.execute("DELETE FROM files")
    await database.execute("UPDATE spaces SET stored_file_bytes=1024")
    await database.execute(
        """INSERT INTO file_byte_reservations(id,space_id,bytes,created_at)
           VALUES($1,$2,1024,now()-interval '16 minutes')""",
        uuid4(),
        world.space,
    )
    attached = await files.upload_thread(world.thread, "note.txt", _body(b"hello"), 5)
    assert attached.file is not None
    assert await world.holds() == 1 and await world.stored() == 1024 + 5


async def test_overlapping_unmeasured_project_uploads_share_the_allowance(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """ProjectFileTests.Two_overlapping_chunked_project_uploads_share_the_space_quota_concurrently."""
    world = await _world(tmp_path, database, app_pool, megabytes=3)
    first_size, second_size = 1_200_000, 700 * 1024
    files, gate = _gated(world)

    first = asyncio.create_task(
        files.upload_project(world.project, "one.bin", _body(b"1" * first_size), None)
    )
    await asyncio.wait_for(gate.entered.wait(), 15)
    # With no length declared the first holds one step, not the whole file limit.
    assert await world.stored() == _MEGABYTE
    second = await files.upload_project(world.project, "two.bin", _body(b"2" * second_size), None)
    assert second.file is not None

    gate.release.set()
    completed = await first
    assert completed.file is not None and completed.file.size == first_size
    assert await world.holds() == 0
    assert await world.stored() == first_size + second_size

    # One that outgrows the room is stopped as its hold fails to grow, and leaves nothing.
    over = await files.upload_project(world.project, "three.bin", _body(b"3" * 2 * _MEGABYTE), None)
    assert over.problem == "space_full"
    assert await world.holds() == 0
    assert await world.stored() == first_size + second_size
    assert world.on_disk() == 2


async def test_a_hold_that_expired_says_so_and_one_kept_alive_does_not(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ProjectFileTests.A_chunked_upload_that_keeps_extending_survives_past_hold_lifetime_and_
    an_expired_hold_reports_why, and A_known_length_upload_that_keeps_streaming_renews_its_hold_
    past_hold_lifetime / ..._stops_mid_stream_when_its_hold_already_expired."""
    world = await _world(tmp_path, database, app_pool, megabytes=4)
    files, gate = _gated(world)

    # Stalled past the hold's lifetime, another upload reaps the hold before this one is kept.
    stalled = asyncio.create_task(
        files.upload_project(world.project, "stalled.bin", _body(b"s" * 1024), 1024)
    )
    await asyncio.wait_for(gate.entered.wait(), 15)
    await database.execute(
        "UPDATE file_byte_reservations SET created_at=now()-interval '16 minutes'"
    )
    reaper = await files.upload_project(world.project, "reaper.bin", _body(b"r" * 64), 64)
    assert reaper.file is not None
    gate.release.set()
    expired = await stalled
    assert expired.file is None and expired.problem == "upload_expired"
    assert await world.holds() == 0 and await world.stored() == 64
    assert world.on_disk() == 1

    # A measured upload that keeps arriving renews its hold every five minutes.
    clock = [1000.0]
    monkeypatch.setattr(file_service, "monotonic", lambda: clock[0])
    files = world.files()

    async def slow() -> AsyncIterator[bytes]:
        yield b"a" * 512
        await database.execute(
            "UPDATE file_byte_reservations SET created_at=now()-interval '14 minutes'"
        )
        clock[0] += 301
        yield b"b" * 256
        renewed = await database.fetchval(
            "SELECT created_at > now()-interval '1 minute' FROM file_byte_reservations"
        )
        assert renewed
        yield b"c" * 256

    steady = await files.upload_project(world.project, "steady.bin", slow(), 1024)
    assert steady.file is not None and steady.file.size == 1024

    # One whose hold is already gone when it comes to renew stops there.
    async def late() -> AsyncIterator[bytes]:
        yield b"a" * 512
        await database.execute("DELETE FROM file_byte_reservations")
        await database.execute(
            "UPDATE spaces SET stored_file_bytes=stored_file_bytes-1024 WHERE id=$1", world.space
        )
        clock[0] += 301
        yield b"b" * 512

    stopped = await files.upload_project(world.project, "late.bin", late(), 1024)
    assert stopped.problem == "upload_expired"
    assert await world.holds() == 0 and await world.stored() == 64 + 1024
    assert world.on_disk() == 2

    response = await world.client.post(
        f"/api/spaces/{world.space}/projects/{uuid4()}/files?name=x.txt", content=b"x"
    )
    assert response.status_code == 404 and not response.content
    await world.client.aclose()


@pytest.mark.parametrize("owner_kind", ["thread", "project"])
@pytest.mark.parametrize("declared", [True, False])
async def test_uploads_racing_for_the_last_room_never_pass_the_allowance(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    owner_kind: str,
    declared: bool,
) -> None:
    """Whichever way they interleave, the space ends within its allowance, every upload that was
    refused left nothing behind, and nothing stays held."""
    world = await _world(tmp_path, database, app_pool)
    size = 300 * 1024
    fits = _MEGABYTE // size

    async def upload(index: int) -> file_service.UploadResult:
        files = world.files()
        body = _body(bytes([65 + index]) * size, 16 * 1024)
        length = size if declared else None
        if owner_kind == "thread":
            return await files.upload_thread(world.thread, f"{index}.bin", body, length)
        return await files.upload_project(world.project, f"{index}.bin", body, length)

    results = await asyncio.gather(*(upload(index) for index in range(8)))

    kept = [result for result in results if result.file is not None]
    assert 1 <= len(kept) <= fits
    assert {result.problem for result in results if result.file is None} <= {"space_full"}
    assert await world.stored() == len(kept) * size <= _MEGABYTE
    assert await world.rows() == len(kept) == world.on_disk()
    assert await world.holds() == 0
    if declared and owner_kind == "project":
        # A measured project upload holds its whole size first, so as many fit as there is room.
        assert len(kept) == fits
    await world.client.aclose()
