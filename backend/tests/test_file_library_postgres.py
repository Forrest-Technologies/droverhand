"""The files library: series, versions, filters, paging, and audience."""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files import FileSettings
from drover.files.library import LibraryQuery, list_library
from drover.files.series import join_bot_share


async def _client(app: object, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),  # type: ignore[arg-type]
        base_url="https://app.example.test",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID, UUID]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot, other_bot = uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Files','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
                                      capabilities,operator_capabilities,last_seen_at)
           VALUES($1,$2,'text','Text','available','{}','{}',now())""",
        space,
        connection,
    )
    for identifier, name in ((bot, "atlas"), (other_bot, "nova")):
        await database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                                model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
               VALUES($1,$2,$3,$3,'','',$4,'text','private','active',0,$5)""",
            identifier,
            space,
            name,
            connection,
            owner.user_id,
        )
        await database.execute(
            "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
            space,
            identifier,
        )
    return owner, member, space, bot, other_bot


async def _thread(
    database: asyncpg.Connection[Any],
    space: UUID,
    user: UUID,
    bot: UUID,
    *,
    main: bool = True,
) -> tuple[UUID, UUID]:
    thread, message = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
           last_activity_at,is_main) VALUES($1,$2,$3,$4,$3,'chat',now(),$5)""",
        thread,
        space,
        user,
        bot,
        main,
    )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
           VALUES($1,$2,$3,$4,'assistant','[]',now())""",
        message,
        space,
        user,
        thread,
    )
    return thread, message


async def _file(
    database: asyncpg.Connection[Any],
    space: UUID,
    audience: UUID,
    thread: UUID,
    message: UUID | None,
    *,
    name: str,
    bot: UUID | None,
    user: UUID | None,
    sha: str = "a" * 64,
    series: UUID | None = None,
    version: int = 1,
    created: datetime | None = None,
    pending: bool = False,
) -> UUID:
    identifier = uuid4()
    await database.execute(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
           created_by_user_id,created_by_bot_id,thread_id,message_id,series_id,version,created_at)
           VALUES($1,$2,$3,$4,$5,'text/plain',4,$6,$7,$8,$9,$10,$11,$12,$13)""",
        identifier,
        space,
        audience,
        f"{space.hex}/{identifier.hex}",
        name,
        sha,
        user,
        bot,
        thread,
        None if pending else message,
        series or identifier,
        version,
        created or datetime.now(UTC),
    )
    return identifier


async def test_a_file_shared_again_under_the_same_name_becomes_the_next_version(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, first = await _thread(database, space, owner.user_id, bot)
    series = await _file(
        database, space, owner.user_id, thread, first, name="plan.md", bot=bot, user=None
    )
    for index, digest in enumerate(("b" * 64, "c" * 64), start=2):
        message = uuid4()
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
               VALUES($1,$2,$3,$4,'assistant','[]',now())""",
            message,
            space,
            owner.user_id,
            thread,
        )
        pending = await _file(
            database,
            space,
            owner.user_id,
            thread,
            message,
            name="plan.md",
            bot=bot,
            user=None,
            sha=digest,
            pending=True,
        )
        scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
        async with scope.begin() as work:
            joined = await join_bot_share(
                work.connection,
                pending_id=pending,
                thread_id=thread,
                bot_id=bot,
                message_id=message,
                caption=None,
            )
            await work.commit()
        assert joined is not None and joined.unchanged is False
        assert joined.file.id == pending
        row = await database.fetchrow("SELECT series_id, version FROM files WHERE id=$1", pending)
        assert row is not None
        assert row["series_id"] == series
        assert row["version"] == index


async def test_identical_bytes_shared_again_add_no_version(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, first = await _thread(database, space, owner.user_id, bot)
    kept = await _file(
        database, space, owner.user_id, thread, first, name="plan.md", bot=bot, user=None
    )
    message = uuid4()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
           VALUES($1,$2,$3,$4,'assistant','[]',now())""",
        message,
        space,
        owner.user_id,
        thread,
    )
    pending = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="plan.md",
        bot=bot,
        user=None,
        pending=True,
    )
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with scope.begin() as work:
        joined = await join_bot_share(
            work.connection,
            pending_id=pending,
            thread_id=thread,
            bot_id=bot,
            message_id=message,
            caption=None,
        )
        await work.commit()
    assert joined is not None and joined.unchanged is True
    assert joined.file.id == kept
    assert joined.file.message_id == first
    assert await database.fetchval("SELECT count(*) FROM files WHERE thread_id=$1", thread) == 1
    assert await database.fetchval("SELECT message_id FROM files WHERE id=$1", kept) == first


async def test_a_persons_upload_never_joins_a_series(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    first = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="notes.txt",
        bot=None,
        user=owner.user_id,
    )
    second = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="notes.txt",
        bot=None,
        user=owner.user_id,
        sha="b" * 64,
    )
    rows = await database.fetch(
        "SELECT id, series_id, version FROM files WHERE id=ANY($1::uuid[]) ORDER BY id",
        [first, second],
    )
    assert {row["series_id"] for row in rows} == {first, second}
    assert {row["version"] for row in rows} == {1}


async def test_the_same_name_from_another_bot_or_conversation_is_a_separate_entry(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, other_bot = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    other_thread, other_message = await _thread(database, space, owner.user_id, other_bot)
    first = await _file(
        database, space, owner.user_id, thread, message, name="notes.md", bot=bot, user=None
    )
    pending = await _file(
        database,
        space,
        owner.user_id,
        other_thread,
        other_message,
        name="notes.md",
        bot=other_bot,
        user=None,
        sha="b" * 64,
        pending=True,
    )
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with scope.begin() as work:
        joined = await join_bot_share(
            work.connection,
            pending_id=pending,
            thread_id=other_thread,
            bot_id=other_bot,
            message_id=other_message,
            caption=None,
        )
        await work.commit()
    assert joined is not None
    row = await database.fetchrow("SELECT series_id, version FROM files WHERE id=$1", pending)
    assert row is not None
    assert row["series_id"] == pending
    assert row["version"] == 1
    assert first != pending


async def test_two_share_calls_racing_on_the_same_name_get_different_versions(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, first = await _thread(database, space, owner.user_id, bot)
    await _file(database, space, owner.user_id, thread, first, name="plan.md", bot=bot, user=None)
    pending: list[tuple[UUID, UUID]] = []
    for digest in ("b" * 64, "c" * 64):
        message = uuid4()
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
               VALUES($1,$2,$3,$4,'assistant','[]',now())""",
            message,
            space,
            owner.user_id,
            thread,
        )
        file_id = await _file(
            database,
            space,
            owner.user_id,
            thread,
            message,
            name="plan.md",
            bot=bot,
            user=None,
            sha=digest,
            pending=True,
        )
        pending.append((file_id, message))

    async def share(file_id: UUID, message: UUID) -> int:
        scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
        async with scope.begin() as work:
            joined = await join_bot_share(
                work.connection,
                pending_id=file_id,
                thread_id=thread,
                bot_id=bot,
                message_id=message,
                caption=None,
            )
            await work.commit()
        assert joined is not None
        version = await database.fetchval("SELECT version FROM files WHERE id=$1", file_id)
        assert isinstance(version, int)
        return version

    versions = await asyncio.gather(*(share(file_id, message) for file_id, message in pending))
    assert sorted(versions) == [2, 3]


async def test_two_first_shares_of_the_same_name_become_one_series(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, _ = await _thread(database, space, owner.user_id, bot)
    pending: list[tuple[UUID, UUID]] = []
    for digest in ("b" * 64, "c" * 64):
        message = uuid4()
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
               VALUES($1,$2,$3,$4,'assistant','[]',now())""",
            message,
            space,
            owner.user_id,
            thread,
        )
        file_id = await _file(
            database,
            space,
            owner.user_id,
            thread,
            message,
            name="plan.md",
            bot=bot,
            user=None,
            sha=digest,
            pending=True,
        )
        pending.append((file_id, message))

    async def share(file_id: UUID, message: UUID) -> tuple[UUID, int]:
        scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
        async with scope.begin() as work:
            joined = await join_bot_share(
                work.connection,
                pending_id=file_id,
                thread_id=thread,
                bot_id=bot,
                message_id=message,
                caption=None,
            )
            await work.commit()
        assert joined is not None
        row = await database.fetchrow("SELECT series_id, version FROM files WHERE id=$1", file_id)
        assert row is not None
        return row["series_id"], row["version"]

    joined = await asyncio.gather(*(share(file_id, message) for file_id, message in pending))
    assert len({series for series, _ in joined}) == 1
    assert sorted(version for _, version in joined) == [1, 2]


async def test_library_filters_paging_and_literal_wildcards(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, bot, other_bot = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    other_thread, other_message = await _thread(database, space, owner.user_id, other_bot)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    names = ["plan.md", "100%.txt", "under_score.txt", "notes.txt"]
    ids = []
    for index, name in enumerate(names):
        ids.append(
            await _file(
                database,
                space,
                owner.user_id,
                thread,
                message,
                name=name,
                bot=bot if index < 3 else None,
                user=None if index < 3 else owner.user_id,
                created=start + timedelta(minutes=index),
            )
        )
    await _file(
        database,
        space,
        owner.user_id,
        other_thread,
        other_message,
        name="other.md",
        bot=other_bot,
        user=None,
        created=start + timedelta(minutes=10),
    )
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(tmp_path / "files")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with await _client(app, tickets, owner) as client:
        listed = await client.get(f"/api/spaces/{space}/files")
        bot_only = await client.get(f"/api/spaces/{space}/files", params={"bot": str(bot)})
        person = await client.get(f"/api/spaces/{space}/files", params={"source": "person"})
        percent = await client.get(f"/api/spaces/{space}/files", params={"q": "%"})
        under = await client.get(f"/api/spaces/{space}/files", params={"q": "_"})
        first = await client.get(f"/api/spaces/{space}/files", params={"limit": 2})
        second = await client.get(
            f"/api/spaces/{space}/files", params={"limit": 2, "after": first.json()["next"]}
        )
        missing = await client.get(f"/api/spaces/{space}/files", params={"bot": str(uuid4())})
        too_big = await client.get(f"/api/spaces/{space}/files", params={"limit": 101})
    assert listed.status_code == 200
    assert {item["file"]["name"] for item in listed.json()["entries"]} == {
        "plan.md",
        "100%.txt",
        "under_score.txt",
        "notes.txt",
        "other.md",
    }
    assert {item["file"]["name"] for item in bot_only.json()["entries"]} == {
        "plan.md",
        "100%.txt",
        "under_score.txt",
        "notes.txt",
    }
    assert [item["file"]["name"] for item in person.json()["entries"]] == ["notes.txt"]
    assert [item["file"]["name"] for item in percent.json()["entries"]] == ["100%.txt"]
    assert [item["file"]["name"] for item in under.json()["entries"]] == ["under_score.txt"]
    first_ids = [item["file"]["id"] for item in first.json()["entries"]]
    second_ids = [item["file"]["id"] for item in second.json()["entries"]]
    assert len(first_ids) == 2 and first.json()["next"]
    assert set(first_ids).isdisjoint(second_ids)
    newer = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="later.md",
        bot=bot,
        user=None,
        created=start + timedelta(days=1),
    )
    async with await _client(app, tickets, owner) as client:
        rest = await client.get(
            f"/api/spaces/{space}/files", params={"limit": 2, "after": first.json()["next"]}
        )
    rest_ids = [item["file"]["id"] for item in rest.json()["entries"]]
    assert str(newer) not in rest_ids
    assert set(first_ids).isdisjoint(rest_ids)
    assert missing.status_code == 404
    assert too_big.status_code == 400
    del ids


async def test_a_bot_with_many_files_pages_every_series(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for index in range(250):
        await _file(
            database,
            space,
            owner.user_id,
            thread,
            message,
            name=f"file-{index}.txt",
            bot=bot,
            user=None,
            created=start + timedelta(seconds=index),
        )
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(tmp_path / "files")
    app = create_app(app_pool, tickets, file_settings=settings)
    seen: list[str] = []
    after = None
    async with await _client(app, tickets, owner) as client:
        while True:
            params: dict[str, str | int] = {"limit": 100}
            if after:
                params["after"] = after
            page = await client.get(f"/api/spaces/{space}/bots/{bot}/files", params=params)
            assert page.status_code == 200
            body = page.json()
            seen.extend(item["file"]["id"] for item in body["entries"])
            after = body["next"]
            if not after:
                break
        library = await client.get(f"/api/spaces/{space}/files", params={"limit": 100})
    assert len(seen) == 250
    assert len(set(seen)) == 250
    assert library.status_code == 200


async def test_library_hides_another_members_private_files_and_another_space(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, member, space, bot, _ = await _seed(database, app_pool)
    own_thread, own_message = await _thread(database, space, owner.user_id, bot)
    other_thread, other_message = await _thread(database, space, member.user_id, bot)
    own = await _file(
        database, space, owner.user_id, own_thread, own_message, name="own.txt", bot=bot, user=None
    )
    hidden = await _file(
        database,
        space,
        member.user_id,
        other_thread,
        other_message,
        name="secret.txt",
        bot=bot,
        user=None,
    )
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(tmp_path / "files")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with await _client(app, tickets, owner) as client:
        listed = await client.get(f"/api/spaces/{space}/files")
        versions = await client.get(f"/api/spaces/{space}/files/{hidden}/versions")
        own_versions = await client.get(f"/api/spaces/{space}/files/{own}/versions")
    assert [item["file"]["name"] for item in listed.json()["entries"]] == ["own.txt"]
    assert versions.status_code == 404
    assert own_versions.status_code == 200
    other = await Accounts(app_pool).register(
        f"{uuid4()}@example.test", "Other", secrets.token_urlsafe(24), None
    )
    other_space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", other.user_id
    )
    async with await _client(app, tickets, other) as client:
        foreign = await client.get(f"/api/spaces/{space}/files")
        foreign_versions = await client.get(f"/api/spaces/{space}/files/{own}/versions")
        empty = await client.get(f"/api/spaces/{other_space}/files")
    assert foreign.status_code == 404
    assert foreign_versions.status_code == 404
    assert empty.status_code == 200
    assert empty.json()["entries"] == []


async def test_versions_are_listed_newest_first(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    series = await _file(
        database, space, owner.user_id, thread, message, name="plan.md", bot=bot, user=None
    )
    second = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="plan.md",
        bot=bot,
        user=None,
        sha="b" * 64,
        series=series,
        version=2,
    )
    third = await _file(
        database,
        space,
        owner.user_id,
        thread,
        message,
        name="plan.md",
        bot=bot,
        user=None,
        sha="c" * 64,
        series=series,
        version=3,
    )
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(tmp_path / "files")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with await _client(app, tickets, owner) as client:
        listed = await client.get(f"/api/spaces/{space}/files")
        versions = await client.get(f"/api/spaces/{space}/files/{third}/versions")
    assert listed.json()["entries"][0]["versionCount"] == 3
    assert listed.json()["entries"][0]["file"]["id"] == str(third)
    assert [item["fileId"] for item in versions.json()] == [str(third), str(second), str(series)]
    assert [item["version"] for item in versions.json()] == [3, 2, 1]


async def test_the_migration_starts_each_row_as_its_own_series(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot, _ = await _seed(database, app_pool)
    thread, message = await _thread(database, space, owner.user_id, bot)
    identifier = uuid4()
    await database.execute(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
           created_by_bot_id,thread_id,message_id,created_at)
           VALUES($1,$2,$3,$4,'legacy.txt','text/plain',4,$5,$6,$7,$8,now())""",
        identifier,
        space,
        owner.user_id,
        f"{space.hex}/{identifier.hex}",
        "d" * 64,
        bot,
        thread,
        message,
    )
    row = await database.fetchrow("SELECT series_id, version FROM files WHERE id=$1", identifier)
    assert row is not None
    assert row["series_id"] == identifier
    assert row["version"] == 1
    other = await Accounts(app_pool).register(
        f"{uuid4()}@example.test", "Second", secrets.token_urlsafe(24), None
    )
    del other
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with scope.begin() as work:
        page = await list_library(work.connection, LibraryQuery())
        await work.commit()
    assert any(entry.file.id == identifier for entry in page.entries)
