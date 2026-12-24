"""What a conversation search finds, for whom, and what it refuses."""

import json
import logging
from contextlib import aclosing
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from search_world import START, World

from drover.data import DatabasePool
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.threads.search import Search, search
from drover.threads.search_limits import SearchLimiter, SearchLimits


@pytest.fixture(params=["indexed", "window"])
async def world(
    request: pytest.FixtureRequest, database: asyncpg.Connection, app_pool: DatabasePool
) -> World:
    """Each rule here holds on both paths, so each test runs on both."""
    world = await World.create(database, app_pool)
    if request.param == "window":
        await world.use_window()
    return world


async def test_excludes_messages_from_removed_bots(world: World) -> None:
    removed = await world.add_bot("Removed")
    kept = await world.say(await world.add_thread(), "A lantern")
    gone = await world.say(await world.add_thread(bot=removed), "Another lantern")
    assert await world.found("lantern") == {kept, gone}
    await world.database.execute("UPDATE bots SET status='removed' WHERE id=$1", removed)
    assert await world.found("lantern") == {kept}


async def test_delegation_hit_returns_root_bot_id_and_delegation_origin(world: World) -> None:
    researcher, reader = await world.add_bot("Researcher"), await world.add_bot("Reader")
    project = await world.add_project("Lanterns")
    home = await world.add_thread(is_main=True)
    child = await world.add_thread(bot=researcher, origin="delegation", project_id=project)
    grandchild = await world.add_thread(bot=reader, origin="delegation")
    root = await _run(world, home, world.bot)
    middle = await _run(world, child, researcher, parent=root, root=root, depth=1)
    await _run(world, grandchild, reader, parent=middle, root=root, depth=2)
    for thread in (home, child, grandchild):
        await world.say(thread, "Look for the lantern", role="assistant")

    hits = {hit["threadId"]: hit for hit in (await world.find("lantern"))["hits"]}
    assert {thread: (hit["origin"], hit["rootBotId"]) for thread, hit in hits.items()} == {
        home: ("chat", None),
        child: ("delegation", world.bot),
        grandchild: ("delegation", world.bot),
    }
    assert hits[home]["inMainConversation"] and not hits[child]["inMainConversation"]
    assert (hits[home]["projectId"], hits[child]["projectId"]) == (None, project)
    assert (hits[child]["botId"], hits[child]["botName"]) == (researcher, "Researcher")


async def _run(
    world: World,
    thread: UUID,
    bot: UUID,
    *,
    parent: UUID | None = None,
    root: UUID | None = None,
    depth: int = 0,
) -> UUID:
    run = uuid7()
    await world.database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,parent_run_id,
               root_run_id,depth,status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$6,$7,$8,'completed',false,0,0)""",
        run,
        world.space,
        thread,
        bot,
        world.person,
        parent,
        root or run,
        depth,
    )
    return run


async def test_filters_by_bot_project_thread_date_and_sender(world: World) -> None:
    project, bot = await world.add_project("Harbour"), await world.add_bot("Pilot")
    plain, planned = await world.add_thread(), await world.add_thread(bot=bot, project_id=project)
    asked = await world.say(plain, "Is the lantern lit?")
    answered = await world.say(plain, "The lantern is lit.", role="assistant")
    noted = await world.say(planned, "Buy a lantern")
    at = await world.database.fetchval("SELECT created_at FROM messages WHERE id=$1", answered)

    assert await world.found("lantern") == {asked, answered, noted}
    assert await world.found("lantern", botIds=[str(bot)]) == {noted}
    many = [str(uuid7()) for _ in range(49)] + [str(bot)]
    assert await world.found("lantern", botIds=many) == {noted}
    assert await world.found("lantern", botIds=[]) == {asked, answered, noted}
    assert await world.found("lantern", projectId=str(project)) == {noted}
    assert await world.found("lantern", threadId=str(plain)) == {asked, answered}
    assert await world.found("lantern", since=at.isoformat()) == {answered, noted}
    assert await world.found("lantern", until=at.isoformat()) == {asked, answered}
    assert await world.found("lantern", since=at, until=at) == {answered}
    assert await world.found("lantern", **{"from": "Person"}) == {asked, noted}
    assert await world.found("lantern", **{"from": "Bot"}) == {answered}
    both = {"from": "Person", "threadId": str(plain), "botIds": [str(world.bot)]}
    assert await world.found("lantern", **both) == {asked}


async def test_never_returns_other_space_or_other_users_private_threads(world: World) -> None:
    other = await world.add_person(world.space, role="owner")
    mine = await world.say(await world.add_thread(), "My lantern")
    own_shared = await world.say(await world.add_thread(shared=True), "The lantern I shared")
    shared = await world.say(await world.add_thread(owner=other, shared=True), "Our lantern")
    private = await world.say(await world.add_thread(owner=other), "Their lantern")
    space = await world.add_space(uuid7())
    bot = await world.add_bot("Elsewhere", space=space)
    stranger = await world.add_person(space)
    away = await world.add_thread(space=space, bot=bot, owner=stranger, shared=True)
    await world.say(away, "A lantern elsewhere")
    thread = await world.add_thread()
    await world.say(thread, "An earlier lantern", shelved_at=START)
    await world.say(thread, "A lantern that waits", position=None)
    await world.say(await world.add_thread(archived_at=START), "An archived lantern")

    assert await world.found("lantern") == {mine, own_shared, shared}
    assert await world.found("lantern", mineOnly=True) == {mine, own_shared}
    assert await world.found("lantern", person=other) == {own_shared, shared, private}
    assert await world.found("lantern", person=other, mineOnly=True) == {shared, private}
    # A filter that names what the person cannot read finds nothing in it.
    assert await world.found("lantern", threadId=str(away)) == set()
    assert await world.found("lantern", botIds=[str(bot)]) == set()


async def test_a_person_finds_a_message_by_the_names_it_mentions(world: World) -> None:
    message = await world.say(
        await world.add_thread(),
        [
            {"type": "text", "text": "Ask"},
            {"type": "bot_mention", "bot_id": str(world.bot), "bot_name": "Librarian"},
            {"type": "skill_reference", "name": "release-notes"},
        ],
    )
    (hit,) = (await world.find("librarian"))["hits"]
    assert hit["messageId"] == message
    start, length = hit["matches"][0]["start"], hit["matches"][0]["length"]
    assert hit["snippet"][start : start + length] == "Librarian"
    assert await world.found("release-notes") == {message}


async def _refused(world: World, policy: Policy | None = None, **body: Any) -> Problem:
    with pytest.raises(Problem) as refused:
        await world.find(body.pop("query", "lantern"), policy=policy, **body)
    return refused.value


async def test_invalid_date_range_returns_400(world: World) -> None:
    late, early = "2026-11-02T00:00:00Z", "2026-11-01T00:00:00Z"
    refused = await _refused(world, since=late, until=early)
    assert (refused.status, refused.title) == (400, "Start date must be before end date.")
    assert (await world.find("lantern", since=early, until=late))["hits"] == []
    blank = await _refused(world, query=" \n")
    assert (blank.status, blank.title) == (400, "Say what to look for.")


async def test_a_raised_candidate_limit_searches_past_the_default_window(world: World) -> None:
    await world.use_window()
    thread = await world.add_thread()
    oldest = await world.say(thread, "The oldest lantern")
    await world.database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,parts,created_at)
           SELECT gen_random_uuid(),$1,$2,$3,n + 10,'user','[{"type":"text","text":"other"}]',
                  $4::timestamptz + n * interval '1 second'
           FROM generate_series(1,2000) n""",
        world.space,
        world.person,
        thread,
        START.replace(month=12),
    )
    first = await world.find("lantern")
    assert (first["hits"], first["window"], first["indexed"]) == ([], 2000, False)
    assert await world.found("lantern", before=first["older"]) == {oldest}
    for value, window in (("2001", 2001), ("No limit", 2147483647)):
        raised = Policy.resolve("self_hosted", {"MaxSearchCandidates": value})
        found = await world.find("lantern", policy=raised)
        assert [hit["messageId"] for hit in found["hits"]] == [oldest]
        assert (found["window"], found["older"]) == (window, None)
    # A space can only make the window smaller.
    await world.database.execute(
        """UPDATE spaces SET settings = '{"max_search_candidates": 100}' WHERE id=$1""",
        world.space,
    )
    assert (await world.find("lantern"))["window"] == 100
    await world.database.execute(
        """UPDATE spaces SET settings = '{"max_search_candidates": 9000}' WHERE id=$1""",
        world.space,
    )
    assert (await world.find("lantern"))["window"] == 2000


async def test_the_length_and_time_limits_come_from_the_policy(world: World) -> None:
    await world.say(await world.add_thread(), "A lantern")
    refused = await _refused(world, query="x" * 201)
    assert (refused.status, refused.title) == (400, "Search for at most 200 characters.")
    # As the composer counts them: one of these is two.
    assert (await _refused(world, query="\N{LATIN CROSS}" * 200 + "\N{FIRE}")).status == 400
    raised = Policy.resolve("self_hosted", {"MaxSearchQueryLength": "300"})
    assert (await world.find("x" * 300, policy=raised))["hits"] == []
    unlimited = Policy.resolve(
        "self_hosted", {"MaxSearchQueryLength": "No limit", "MaxSearchSeconds": "No limit"}
    )
    assert (await world.find("word " * 2000, policy=unlimited))["hits"] == []
    assert SearchLimits.resolve(unlimited).milliseconds == 0
    assert SearchLimits.resolve(Policy.resolve()).milliseconds == 5000

    # The time is the database's own statement limit, and passing it is said without the words.
    await world.database.execute(
        """CREATE OR REPLACE FUNCTION message_search_text(parts jsonb) RETURNS text
           LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(20); RETURN ''; END $$"""
    )
    short = Policy.resolve("self_hosted", {"MaxSearchSeconds": "1"})
    slow = await _refused(world, policy=short)
    assert slow.status == 503 and slow.title.startswith("The search took too long.")


async def test_a_query_postgresql_cannot_read_is_refused_without_repeating_it(
    world: World,
) -> None:
    policy = Policy.resolve("self_hosted", {"MaxSearchQueryLength": "No limit"})
    long = " ".join(f"sentinel{number:06d}" for number in range(100_000))
    refused = await _refused(world, policy=policy, query=long)
    assert (refused.status, refused.title) == (400, "Search for fewer words.")
    assert refused.__cause__ is None and refused.__suppress_context__


async def test_query_text_never_appears_in_server_logs(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/threads/search"
    message = await world.say(await world.add_thread(), "The word is xylophone-secret-99")
    async with aclosing(client):
        for indexed in (True, False):
            if not indexed:
                await world.use_window()
            found = await client.post(path, json={"query": "xylophone-secret-99"})
            assert [hit["messageId"] for hit in found.json()["hits"]] == [str(message)]
        refused = [
            await client.post(path, json={"query": "xylophone-secret-99 " * 20}),
            await client.post(path, json={"query": "xylophone-secret-99\x00"}),
            await client.post(path, json={"query": ["xylophone-secret-99"]}),
            await client.post(path, json={"query": "xylophone-secret-99", "since": "soon"}),
        ]
        assert [answer.status_code for answer in refused] == [400] * 4
        assert not [answer for answer in refused if "xylophone" in answer.text]
    # asyncio and the test's own HTTP client are not the server; neither names the words anyway.
    assert "xylophone" not in caplog.text and "secret-99" not in caplog.text
    for table in ("sys.audit", "audit_log"):
        rows = await database.fetch(f"SELECT x::text AS whole FROM {table} x")  # noqa: S608
        assert not [row for row in rows if "xylophone" in row["whole"]]


async def test_an_earlier_client_reads_the_fields_it_knows(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/threads/search"
    thread = await world.add_thread(title="Evening")
    said = [await world.say(thread, "lantern " * (1 + place % 4)) for place in range(65)]
    async with aclosing(client):
        pages, cursor = [], None
        while True:
            # It sends back only the two parts of a cursor it knows.
            body = {"query": "lantern", "mineOnly": False, "before": cursor}
            page = (await client.post(path, json=body)).json()
            pages.append([hit["messageId"] for hit in page["hits"]])
            if not page["older"]:
                break
            cursor = {key: page["older"][key] for key in ("sentAt", "messageId")}
    assert [len(page) for page in pages] == [30, 30, 5]
    assert sorted(hit for page in pages for hit in page) == sorted(map(str, said))


def test_the_request_takes_the_names_the_contract_gives() -> None:
    body = Search.model_validate(json.loads('{"query": "a", "from": "Bot", "skip": 50}'))
    assert body.filters() == (False, None, None, None, None, None, "assistant")
    for wrong in ({"from": "Somebody"}, {"more": "files"}, {"skip": -1}, {"since": "2026-11-01"}):
        with pytest.raises(ValueError):
            Search.model_validate({"query": "a"} | wrong)


async def test_a_search_leaves_nothing_leased_after_a_refusal(world: World) -> None:
    limiter = SearchLimiter()
    policy = Policy.resolve("self_hosted", {"MaxConcurrentSearchesPerUser": "1"})
    for query in ("x" * 201, "lantern", "lantern"):
        body = Search.model_validate({"query": query})
        if len(query) > 200:
            with pytest.raises(Problem):
                await search(world.threads(), body, policy, limiter)
        else:
            await search(world.threads(), body, policy, limiter)
    assert not limiter.users and not limiter.spaces
