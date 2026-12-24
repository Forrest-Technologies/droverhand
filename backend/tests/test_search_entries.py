"""The search_entries table: the trigger that fills it, sharing, and the backfill."""

import json
from uuid import UUID

import asyncpg
import pytest
from search_world import EVERYONE, START, World, text

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.threads.search_backfill import NEWEST, SHOWN, SearchBackfill

_DOCUMENT = "SELECT document::text FROM search_entries WHERE message_id = $1"


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def test_message_insert_update_delete_syncs_search_entry_in_same_transaction(
    world: World,
) -> None:
    thread = await world.add_thread()
    message = UUID(int=7)
    scope = TenantScope(world.pool.raw_pool, TenantContext(world.space, world.person))
    async with scope.begin() as work:
        app = work.connection
        assert await app.fetchval("SELECT current_user") == "drover_app"
        await app.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,parts)
               VALUES($1,$2,$3,$4,1,'user',$5)""",
            message,
            world.space,
            world.person,
            thread,
            json.dumps(text("The migrations are running")),
        )
        entry = await app.fetchrow("SELECT * FROM search_entries WHERE message_id = $1", message)
        assert entry is not None
        assert (entry["kind"], entry["file_id"], entry["thread_id"]) == ("message", None, thread)
        assert entry["audience_user_id"] == world.person
        # English has the stem, simple the word itself and the words English leaves out.
        assert "'migrat'" in entry["document"] and "'migrations'" in entry["document"]
        assert "'the'" in entry["document"]
        await app.execute(
            "UPDATE messages SET parts = $2 WHERE id = $1",
            message,
            json.dumps(text("A backup is running")),
        )
        changed = await app.fetchval(_DOCUMENT, message)
        assert "'backup'" in changed and "'migrat'" not in changed
        await app.execute("DELETE FROM messages WHERE id = $1", message)
        assert await app.fetchval("SELECT count(*) FROM search_entries") == 0
        # Nothing was committed: each entry changed with its message, not after it.
        assert await world.database.fetchval("SELECT count(*) FROM search_entries") == 0


async def test_only_what_a_person_can_find_is_indexed(world: World) -> None:
    thread = await world.add_thread()
    for role in ("system", "tool"):
        await world.say(thread, "hidden words", role=role)
    await world.say(thread, [{"type": "tool_call", "tool_name": "hidden", "arguments": {}}])
    await world.say(thread, [{"type": "reasoning", "text": "hidden words"}], role="assistant")
    await world.say(thread, "  \n ")
    assert await world.database.fetchval("SELECT count(*) FROM search_entries") == 0

    mention = await world.say(
        thread,
        [
            {"type": "text", "text": "Ask"},
            {"type": "bot_mention", "bot_id": str(world.bot), "bot_name": "Librarian"},
            {"type": "skill_reference", "name": "release-notes"},
            {"type": "text", "text": "please"},
        ],
    )
    document = await world.database.fetchval(_DOCUMENT, mention)
    assert all(f"'{word}'" in document for word in ("ask", "librarian", "release-notes", "please"))


async def test_a_change_that_leaves_the_words_alone_does_not_write_the_entry_again(
    world: World,
) -> None:
    message = await world.say(await world.add_thread(), "The same words")
    written = "SELECT xmin::text || ctid::text FROM search_entries WHERE message_id = $1"
    before = await world.database.fetchval(written, message)
    picture = [*text("The same words"), {"type": "image", "file_id": str(UUID(int=3))}]
    await world.database.execute(
        "UPDATE messages SET parts = $2 WHERE id = $1", message, json.dumps(picture)
    )
    await world.database.execute("UPDATE messages SET shelved_at = now() WHERE id = $1", message)
    assert await world.database.fetchval(written, message) == before


async def test_sharing_thread_cascades_audience_to_search_entries(world: World) -> None:
    other = await world.add_person(world.space)
    thread = await world.add_thread()
    message = await world.say(thread, "Budget for the garden")
    theirs = TenantScope(world.pool.raw_pool, TenantContext(world.space, other))
    async with theirs.begin() as work:
        assert await work.connection.fetchval("SELECT count(*) FROM search_entries") == 0
    mine = TenantScope(world.pool.raw_pool, TenantContext(world.space, world.person))
    async with mine.begin() as work:
        await work.connection.execute(
            "UPDATE threads SET audience_user_id = $2 WHERE id = $1", thread, EVERYONE
        )
        await work.commit()
    async with theirs.begin() as work:
        assert await work.connection.fetchval("SELECT message_id FROM search_entries") == message


async def test_backfill_indexes_existing_messages_newest_first_in_batches(world: World) -> None:
    thread, shared = await world.add_thread(), await world.add_thread(shared=True)
    other = await world.add_person(world.space)
    theirs = await world.add_thread(owner=other)
    said = [
        await world.say((thread, shared, theirs)[place % 3], f"Message number {place}")
        for place in range(25)
    ]
    shelved = await world.say(thread, "An earlier version", shelved_at=START)
    waiting = await world.say(thread, "Waits for its place", position=None)
    await world.forget_the_index()

    backfill = SearchBackfill(world.pool, batch=10)
    scope = TenantScope(world.pool.raw_pool, TenantContext(world.space, world.person))
    readable = [message for place, message in enumerate(said) if place % 3 != 2]
    before = await backfill.step(scope, SHOWN, NEWEST)
    assert before is not None and before[1] == readable[-10]
    assert await _indexed(world) == set(readable[-10:])
    assert await backfill.step(scope, SHOWN, before) is None
    assert await _indexed(world) == set(readable)

    # Stopped there and started again, it goes on to the other person's own conversation.
    await backfill.sweep()
    assert await _indexed(world) == {*said, shelved, waiting}
    done = await world.database.fetchval(
        "SELECT search_backfilled_at FROM spaces WHERE id=$1", world.space
    )
    assert done is not None

    written = "SELECT id, xmin::text FROM search_entries ORDER BY id"
    entries = await world.database.fetch(written)
    await backfill.sweep()
    await backfill.index(world.space, [None, world.person, other])
    assert await world.database.fetch(written) == entries


async def _indexed(world: World) -> set[UUID]:
    rows = await world.database.fetch("SELECT message_id FROM search_entries")
    return {row["message_id"] for row in rows}


async def test_backfill_writes_what_the_trigger_writes_and_a_new_space_needs_none(
    world: World,
) -> None:
    thread = await world.add_thread(shared=True)
    for words in ("The migrations are running", "Zürich 東京 v1.2.3", "...", "x" * 3000):
        await world.say(thread, words)
    rows = "SELECT * FROM search_entries ORDER BY id"
    assert (
        await world.database.fetchval("SELECT count(*) FROM sys.search_backfill_due(NULL, 10)") == 0
    )
    written = await world.database.fetch(rows)
    await world.forget_the_index()
    await SearchBackfill(world.pool).sweep()
    assert await world.database.fetch(rows) == written


async def test_one_space_that_cannot_be_indexed_does_not_hold_up_the_others(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    first = await world.say(await world.add_thread(), "In the first space")
    space = await world.add_space(uuid7())
    person = await world.add_person(space)
    bot = await world.add_bot("Other", space=space)
    second = await world.say(
        await world.add_thread(space=space, bot=bot, owner=person), "In the second space"
    )
    await world.forget_the_index()
    transaction = world.database.transaction()
    await transaction.start()
    # A person's delete holds the message. The backfill gives up on it and not the other way round.
    await world.database.execute("SELECT 1 FROM messages WHERE id = $1 FOR UPDATE", first)
    await SearchBackfill(world.pool).sweep()
    await transaction.rollback()
    assert await _indexed(world) == {second}
    assert "LockNotAvailableError" in caplog.text and "first space" not in caplog.text
    await SearchBackfill(world.pool).sweep()
    assert await _indexed(world) == {first, second}


async def test_the_function_that_finds_spaces_to_index_returns_ids_only(world: World) -> None:
    other = await world.add_person(world.space)
    await world.add_thread(shared=True)
    await world.add_thread(owner=other)
    empty = await world.add_space(uuid7())
    await world.forget_the_index()
    due = "SELECT * FROM sys.search_backfill_due($1, $2)"
    async with world.pool.acquire() as app:
        rows = await app.fetch(due, None, 10)
        assert [tuple(row.items()) for row in rows] == [
            (("space_id", world.space), ("user_id", other)),
            (("space_id", empty), ("user_id", None)),
        ]
        assert [row["space_id"] for row in await app.fetch(due, world.space, 10)] == [empty]
        assert [row["space_id"] for row in await app.fetch(due, None, 1)] == [world.space]


async def test_very_long_message_indexes_without_tsvector_overflow(world: World) -> None:
    thread = await world.add_thread()
    words = " ".join(f"w{number:x}" for number in range(20_000))[:100_000]
    # Every character here is a word of its own and takes the most room an entry can.
    dense = (
        " ".join(chr(0x4E00 + number) for number in range(20_000))
        + " "
        + " ".join(
            f"{chr(0xAC00 + number)}-{chr(0x3400 + number % 6000)}" for number in range(11_000)
        )
    )
    for said in (words, dense, "a/b.c-d " * 60_000, " ".join(f"{n:07d}" for n in range(400_000))):
        message = await world.say(thread, said)
        document = await world.database.fetchval(
            "SELECT length(document) FROM search_entries WHERE message_id = $1", message
        )
        assert document > 0
    assert await world.found("w1") >= {
        await world.database.fetchval("SELECT id FROM messages ORDER BY position LIMIT 1")
    }
