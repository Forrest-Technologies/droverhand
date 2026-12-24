"""sys.search_entry_ids: what it may see, what it returns, and that it reads the index."""

import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from search_world import START, World

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7

_CALL = """SELECT * FROM sys.search_entry_ids(
    websearch_to_tsquery('english', $1), $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)"""
_FIRST = (False, None, None, None, None, None, None, None, None, None)


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def _call(
    world: World,
    query: str,
    filters: tuple[Any, ...] = _FIRST,
    limit: int = 50,
    context: TenantContext | None = None,
) -> list[asyncpg.Record]:
    scope = TenantScope(world.pool.raw_pool, context or TenantContext(world.space, world.person))
    async with scope.begin() as work:
        rows = await work.connection.fetch(_CALL, query, *filters, limit)
        await work.commit()
    return list(rows)


async def test_returns_nothing_when_tenant_context_is_unset(world: World) -> None:
    await world.say(await world.add_thread(shared=True), "A quiet harbour")
    assert len(await _call(world, "harbour")) == 1
    for context in (
        TenantContext(),
        TenantContext(space_id=world.space),
        TenantContext(user_id=world.person),
    ):
        assert await _call(world, "harbour", context=context) == []


async def test_isolates_spaces_audiences_removed_bots_and_shelved_versions(world: World) -> None:
    other = await world.add_person(world.space)
    removed = await world.add_bot("Removed")
    mine = await world.add_thread()
    shared = await world.add_thread(owner=other, shared=True)
    own = await world.say(mine, "The harbour at dawn")
    together = await world.say(shared, "The harbour at noon")
    theirs = await world.say(await world.add_thread(owner=other), "The harbour is theirs")
    await world.say(await world.add_thread(archived_at=START), "The harbour is archived")
    await world.say(await world.add_thread(bot=removed), "The harbour of a removed bot")
    await world.database.execute("UPDATE bots SET status='removed' WHERE id=$1", removed)
    await world.say(mine, "The harbour, an earlier version", shelved_at=START)
    await world.say(mine, "The harbour waits for its place", position=None)
    space = await world.add_space(uuid7())
    bot = await world.add_bot("Elsewhere", space=space)
    # The same person in another space, and another person there.
    await world.database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid7(),
        space,
        world.person,
    )
    elsewhere = await world.say(
        await world.add_thread(space=space, bot=bot, shared=True), "The harbour elsewhere"
    )

    assert {row["message_id"] for row in await _call(world, "harbour")} == {own, together}
    mine_only = (True, *_FIRST[1:])
    assert {row["message_id"] for row in await _call(world, "harbour", mine_only)} == {own}
    seen_by_other = await _call(world, "harbour", context=TenantContext(world.space, other))
    assert {row["message_id"] for row in seen_by_other} == {together, theirs}
    there = await _call(world, "harbour", context=TenantContext(space, world.person))
    assert {row["message_id"] for row in there} == {elsewhere}


async def test_each_filter_narrows(world: World) -> None:
    project = await world.add_project("Harbour")
    bot = await world.add_bot("Pilot")
    plain, planned = await world.add_thread(), await world.add_thread(bot=bot, project_id=project)
    first = await world.say(plain, "harbour one")
    answer = await world.say(plain, "harbour two", role="assistant")
    last = await world.say(planned, "harbour three")
    sent = {
        row["id"]: row["created_at"]
        for row in await world.database.fetch("SELECT id, created_at FROM messages")
    }

    async def found(**filters: Any) -> set[UUID]:
        names = ("mine", "bots", "project", "thread", "since", "until", "role")
        values = tuple(filters.get(name) for name in names)
        return {
            row["message_id"] for row in await _call(world, "harbour", (*values, None, None, None))
        }

    assert await found() == {first, answer, last}
    assert await found(bots=[bot]) == {last} == await found(project=project)
    assert await found(thread=plain) == {first, answer}
    assert await found(since=sent[answer]) == {answer, last}
    assert await found(until=sent[answer]) == {first, answer}
    assert await found(role="assistant") == {answer}
    assert await found(role="user") == {first, last}


async def test_returns_ids_rank_and_time_only_and_at_most_fifty_rows(world: World) -> None:
    thread = await world.add_thread()
    for number in range(55):
        await world.say(thread, f"harbour {number}")
    rows = await _call(world, "harbour", limit=1000)
    assert len(rows) == 50
    assert list(rows[0].keys()) == [
        "entry_id",
        "kind",
        "message_id",
        "file_id",
        "rank",
        "created_at",
    ]
    assert len(await _call(world, "harbour", limit=0)) == 1


async def test_plan_uses_bitmap_index_scan_on_gin_index(world: World) -> None:
    """The plan of the function itself, reported by auto_explain, not of a copy of its query."""
    thread = await world.add_thread()
    await world.database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,parts)
           SELECT gen_random_uuid(),$1,$2,$3,n,'user',
                  jsonb_build_array(jsonb_build_object('type','text','text','note ' || n))
           FROM generate_series(1,4000) n""",
        world.space,
        world.person,
        thread,
    )
    await world.database.execute("ANALYZE search_entries")
    reported: list[str] = []
    world.database.add_log_listener(lambda _connection, log: reported.append(log.message))
    await world.database.execute("LOAD 'auto_explain'")
    async with world.database.transaction():
        for setting, value in (
            ("enable_seqscan", "off"),
            ("auto_explain.log_min_duration", "0"),
            ("auto_explain.log_nested_statements", "on"),
            ("auto_explain.log_format", "json"),
            ("auto_explain.log_level", "notice"),
            ("drover.space_id", str(world.space)),
            ("drover.user_id", str(world.person)),
        ):
            await world.database.execute("SELECT set_config($1, $2, true)", setting, value)
        rows = await world.database.fetch(_CALL, "1234", *_FIRST, 30)
    assert len(rows) == 1
    plans = [json.loads(line[line.index("{") :]) for line in reported if "{" in line]
    (plan,) = [plan["Plan"] for plan in plans if "search_entries e" in plan["Query Text"]]
    scans = [node for node in _nodes(plan) if node["Node Type"] == "Bitmap Index Scan"]
    assert "idx_search_entries_document_gin" in {scan["Index Name"] for scan in scans}


def _nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [plan, *(node for child in plan.get("Plans", []) for node in _nodes(child))]


async def test_writes_audit_row_without_query_words(world: World) -> None:
    await world.say(await world.add_thread(), "About quartz-sentinel-42 today")
    assert len(await _call(world, "quartz-sentinel-42")) == 1
    rows = await world.database.fetch(
        "SELECT function_name, row_count, a::text AS whole FROM sys.audit a"
    )
    written = [row for row in rows if row["function_name"] == "search_entry_ids"]
    assert [row["row_count"] for row in written] == [1]
    assert not [row for row in rows if "quartz" in row["whole"] or "sentinel" in row["whole"]]


async def test_keyset_paging_returns_disjoint_ordered_pages(world: World) -> None:
    thread = await world.add_thread()
    for number in range(12):
        # Three ranks, and four messages of one moment in each, so every part of the key counts.
        await world.say(thread, "harbour " * (1 + number % 3), created_at=START)
    pages: list[list[asyncpg.Record]] = []
    after: tuple[Any, ...] = (None, None, None)
    while page := await _call(world, "harbour", (*_FIRST[:7], *after), limit=5):
        pages.append(page)
        after = (page[-1]["rank"], page[-1]["created_at"], page[-1]["entry_id"])
    assert [len(page) for page in pages] == [5, 5, 2]
    keys = [(row["rank"], row["created_at"], row["entry_id"]) for page in pages for row in page]
    assert len({key[2] for key in keys}) == 12 and len({key[0] for key in keys}) == 3
    assert keys == sorted(keys, reverse=True)
