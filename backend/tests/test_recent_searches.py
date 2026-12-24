"""A person's recent searches: theirs alone, bounded by the policy, never logged."""

import logging
from contextlib import aclosing
from pathlib import Path

import asyncpg
import pytest
from search_world import World

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.threads.recent_searches import (
    RecordRecentSearch,
    clear,
    delete_one,
    list_recent,
    record,
)
from drover.threads.service import Threads


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def _record(threads: Threads, policy: Policy, *queries: str) -> None:
    for query in queries:
        await record(threads, policy, RecordRecentSearch(query=query))


async def _kept(threads: Threads, policy: Policy, limit: int = 1000) -> list[object]:
    return [item["query"] for item in await list_recent(threads, policy, limit)]


async def test_upsert_dedupes_without_regard_to_case_and_keeps_the_policy_count(
    world: World,
) -> None:
    threads = world.threads()
    policy = Policy.resolve("self_hosted", {"MaxRecentSearchesPerPerson": "3"})
    await _record(threads, policy, "Garden plan", "migration", "  GARDEN PLAN ")
    assert await _kept(threads, policy) == ["GARDEN PLAN", "migration"]
    other = world.threads(await world.add_person(world.space))
    await _record(other, policy, "theirs")
    await _record(threads, policy, "one", "two")
    assert await _kept(threads, policy) == ["two", "one", "GARDEN PLAN"]
    assert await _kept(threads, policy, 2) == ["two", "one"]
    assert await _kept(other, policy) == ["theirs"]
    # A space can keep fewer than the server allows, never more.
    for setting, kept in ((1, 1), (50, 2)):
        await world.database.execute(
            """UPDATE spaces SET settings = jsonb_build_object(
               'max_recent_searches_per_person', $2::int) WHERE id=$1""",
            world.space,
            setting,
        )
        await _record(threads, policy, f"after {setting}")
        assert len(await _kept(threads, policy)) == kept


async def test_no_limit_keeps_every_row(world: World) -> None:
    policy = Policy.resolve("self_hosted", {"MaxRecentSearchesPerPerson": "No limit"})
    await _record(world.threads(), policy, *(f"query {place}" for place in range(30)))
    assert len(await _kept(world.threads(), policy)) == 30
    # The default keeps the newest twenty, from the next search on.
    await _record(world.threads(), Policy.resolve(), "the last")
    kept = await _kept(world.threads(), policy)
    assert len(kept) == 20 and kept[0] == "the last" and kept[-1] == "query 11"


async def test_a_person_cannot_read_or_delete_another_persons_recent_searches(
    world: World,
) -> None:
    policy = Policy.resolve()
    owner = await world.add_person(world.space, role="owner")
    await _record(world.threads(), policy, "a private matter")
    (mine,) = await list_recent(world.threads(), policy, 8)
    theirs = world.threads(owner)
    assert await list_recent(theirs, policy, 8) == []
    with pytest.raises(Problem) as refused:
        await delete_one(theirs, mine["id"])  # type: ignore[arg-type]
    assert refused.value.status == 404
    await clear(theirs)
    space = await world.add_space(uuid7())
    await clear(world.threads(space=space))
    assert await _kept(world.threads(space=space), policy) == []
    # Nor through SQL as drover_app, whatever the statement names.
    async with TenantScope(world.pool.raw_pool, TenantContext(world.space, owner)).begin() as work:
        app = work.connection
        assert await app.fetchval("SELECT count(*) FROM recent_searches") == 0
        assert await app.execute("DELETE FROM recent_searches") == "DELETE 0"
        assert await app.execute("UPDATE recent_searches SET query='x'") == "UPDATE 0"
    assert await _kept(world.threads(), policy) == ["a private matter"]


async def test_record_list_delete_one_and_clear_all_round_trip(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/searches/recent"
    async with aclosing(client):
        assert (await client.get(path)).json() == []
        for place in range(9):
            made = await client.post(path, json={"query": f" query {place} "})
            assert made.status_code == 200 and made.json()["query"] == f"query {place}"
        listed = (await client.get(path)).json()
        assert [item["query"] for item in listed] == [f"query {n}" for n in range(8, 0, -1)]
        assert listed[0] == made.json()
        assert len((await client.get(path, params={"limit": 3})).json()) == 3
        assert len((await client.get(path, params={"limit": 999})).json()) == 9
        assert (await client.get(path, params={"limit": "many"})).status_code == 400
        gone = f"{path}/{listed[0]['id']}"
        assert (await client.delete(gone)).status_code == 204
        assert (await client.delete(gone)).status_code == 404
        assert (await client.get(path)).json()[0]["query"] == "query 7"
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path)).json() == []


async def test_a_blank_or_overlong_query_is_refused_with_400(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/searches/recent"
    async with aclosing(client):
        for query in ("  ", "x" * 201):
            # The sentence is the one a search gives.
            refused = await client.post(path, json={"query": query})
            searched = await client.post(
                f"/api/spaces/{world.space}/threads/search", json={"query": query}
            )
            assert refused.status_code == searched.status_code == 400
            assert refused.json()["title"] == searched.json()["title"]
        assert (await client.post(path, json={})).status_code == 400
        assert (await client.post(path, json={"query": "x" * 5000})).status_code == 413
        assert (await client.get(path)).json() == []


async def test_a_long_query_is_kept_when_the_operator_allows_it(world: World) -> None:
    policy = Policy.resolve("self_hosted", {"MaxSearchQueryLength": "No limit"})
    long = "".join(chr(0x4E00 + place) for place in range(1300))
    await _record(world.threads(), policy, long, long)
    assert await _kept(world.threads(), policy) == [long]


async def test_the_query_is_never_logged(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/searches/recent"
    async with aclosing(client):
        for body in (
            {"query": "xylophone-secret-99"},
            {"query": "xylophone-secret-99 " * 20},
            {"query": "xylophone-secret-99\x00"},
            {"query": ["xylophone-secret-99"]},
        ):
            answer = await client.post(path, json=body)
            assert answer.status_code == 200 or "xylophone" not in answer.text
        (kept,) = (await client.get(path)).json()
        await client.delete(f"{path}/{kept['id']}")
    assert "xylophone" not in caplog.text and "secret-99" not in caplog.text
    assert not await database.fetchval(
        "SELECT count(*) FROM audit_log a WHERE a::text LIKE '%xylophone%'"
    )
