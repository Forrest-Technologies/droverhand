"""Conversation search over the full-text index, beside the window it replaces."""

import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from search_world import START, World

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.threads.search import _INDEXED, text_query


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def test_indexed_path_matches_window_path_on_fixture(world: World) -> None:
    other = await world.add_person(world.space)
    mine, shared = await world.add_thread(), await world.add_thread(owner=other, shared=True)
    said = (
        "The database migration ran overnight",
        "We are migrating the plans for the garden",
        "Who is on call? The one who is.",
        "Water the garden, not the plans",
        "Zürich and 東京都 are far apart",
        "See https://example.com/garden/plan for more",
        "migrations: a backup, then the plan",
        "Nothing to see here",
    )
    for place, words in enumerate(said):
        role = "assistant" if place % 2 else "user"
        await world.say((mine, shared)[place % 2], words, role=role)
    await world.say(await world.add_thread(owner=other), "Their private garden migration plan")

    expected = {
        "migration plan": 2,
        "garden -migration": 1,
        '"the garden"': 2,
        "who is": 1,
        "garden or overnight": 3,
        "東京": 1,
        "plans gard": 2,
    }
    indexed = {query: await world.find(query) for query in expected}
    await world.use_window()
    window = {query: await world.find(query) for query in expected}
    for query, count in expected.items():
        assert (indexed[query]["indexed"], window[query]["indexed"]) == (True, False)
        assert (indexed[query]["window"], window[query]["window"]) == (0, 2000)
        # The same messages, in the same order, with the same words marked.
        assert indexed[query]["hits"] == window[query]["hits"], query
        assert len(indexed[query]["hits"]) == count, query


async def test_read_back_drops_id_unreadable_under_rls(world: World) -> None:
    other = await world.add_person(world.space)
    mine = await world.say(await world.add_thread(), "My lantern")
    theirs = await world.say(await world.add_thread(owner=other), "Their lantern")
    space = await world.add_space(UUID(int=11))
    away = await world.add_thread(
        space=space, bot=await world.add_bot("Elsewhere", space=space), shared=True
    )
    foreign = await world.say(away, "A foreign lantern")
    # A function that is wrong, and returns what the caller may not read.
    definition = await world.database.fetchval(
        "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.proname = 'search_entry_ids'"
    )
    head = definition[: definition.index("AS $function$")]
    body = """AS $function$ #variable_conflict use_column
        BEGIN
          RETURN QUERY SELECT e.id, e.kind::text, e.message_id, e.file_id, 0.5::real, e.created_at
            FROM public.search_entries e ORDER BY e.created_at DESC;
        END; $function$"""
    await world.database.execute(head + body)
    leaked = await world.database.fetch("SELECT message_id FROM search_entries")
    assert {row["message_id"] for row in leaked} == {mine, theirs, foreign}
    found = await world.find("lantern")
    assert [hit["messageId"] for hit in found["hits"]] == [mine]
    assert found["indexed"] and found["older"] is None


async def test_read_back_looks_up_each_message_and_never_reads_the_whole_space(
    world: World, app_pool: DatabasePool
) -> None:
    await world.say(await world.add_thread(), "A lantern on the pier")
    async with TenantScope(app_pool.raw_pool, TenantContext(world.space, world.person)).begin() as (
        work
    ):
        # What a table of any size would choose: these few rows alone would be read whole.
        await work.connection.execute("SET LOCAL enable_seqscan = off")
        plan = await work.connection.fetchval(
            f"EXPLAIN (FORMAT JSON) {_INDEXED}", "'lantern'", False, *[None] * 9, 31
        )
    (read,) = [
        node
        for node in _nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "messages"
    ]
    assert read["Index Name"] == "pk_messages"
    assert read["Index Cond"] == "(id = found.message_id)"


def _nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [plan, *(node for child in plan.get("Plans", []) for node in _nodes(child))]


async def test_prefix_query_matches_word_prefix_and_handles_punctuation(world: World) -> None:
    thread = await world.add_thread()
    migration = await world.say(thread, "The migration is planned")
    foo = await world.say(thread, "foo then bar")
    for query in ("migrat", "migratio", "Migration", "planned migr"):
        (hit,) = (await world.find(query))["hits"]
        assert hit["messageId"] == migration
        marked = [hit["snippet"][m["start"] :][: m["length"]] for m in hit["matches"]]
        assert "migration" in marked
    # Two letters match no beginning: they would match most of what was said.
    assert await world.found("mi") == set()
    assert await world.found("foo:bar!*") == {foo}
    for query in (
        "'",
        "\\",
        "a'b\\c",
        "((",
        "& | !",
        ":*",
        "<->",
        '"',
        "-",
        "--x",
        "' | 'foo",
        "%_",
    ):
        found = await world.find(query)
        assert isinstance(found["hits"], list), query


def test_the_query_is_put_together_from_what_postgresql_parsed() -> None:
    def query(words: str, english: str, simple: str, *, common: bool = False) -> str:
        return text_query(words, english, simple, common)

    assert query("plans migrat", "'plan' & 'migrat'", "'plans' & 'migrat'") == (
        "( 'plan' & 'migrat' ) | ( 'plan' & 'migrat':* )"
    )
    # A last word English leaves out may be the start of one it keeps.
    assert query("plan for", "'plan'", "'plan' & 'for'", common=True) == (
        "( 'plan' ) | ( ( 'plan' ) & 'for':* )"
    )
    assert query("the who", "", "'the' & 'who'", common=True) == (
        "( 'the' & 'who' ) | ( 'the' & 'who':* )"
    )
    assert query("it''s", "'it''s'", "'it''s'") == "( 'it''s' ) | ( 'it''s':* )"
    for words, english, simple in (
        ("plan -garden", "'plan' & !'garden'", "'plan' & !'garden'"),
        ("plan.", "'plan'", "'plan'"),
        ("ab", "'ab'", "'ab'"),
    ):
        assert query(words, english, simple) == english
    assert query("...", "", "") == ""


async def test_keyset_paging_reaches_every_match_once(world: World) -> None:
    thread = await world.add_thread()
    said = {
        # Few ranks and one moment for many messages, so pages break inside a tie.
        await world.say(thread, "lantern " * (1 + place % 3), created_at=START)
        for place in range(75)
    }
    pages: list[list[dict[str, Any]]] = []
    before = None
    while True:
        page = await world.find("lantern", before=before)
        assert page["indexed"] and page["window"] == 0
        pages.append(page["hits"])
        if page["older"] is None:
            break
        before = page["older"]
        assert before["messageId"] == page["hits"][-1]["messageId"]
    assert [len(page) for page in pages] == [30, 30, 15]
    found = [hit["messageId"] for page in pages for hit in page]
    assert len(found) == 75 and set(found) == said


async def test_falls_back_to_window_path_before_backfill(world: World) -> None:
    message = await world.say(await world.add_thread(), "A lantern")
    await world.forget_the_index()
    found = await world.find("lantern")
    assert [hit["messageId"] for hit in found["hits"]] == [message]
    assert (found["indexed"], found["window"], found["older"]) == (False, 2000, None)


async def test_a_cursor_from_the_window_goes_on_there_after_the_space_is_indexed(
    world: World,
) -> None:
    thread = await world.add_thread()
    early = await world.say(thread, "The first lantern")
    edge = await world.say(thread, "Something else")
    await world.say(thread, "The last lantern")
    sent = await world.database.fetchval("SELECT created_at FROM messages WHERE id=$1", edge)
    found = await world.find("lantern", before={"sentAt": sent, "messageId": edge, "rank": None})
    assert not found["indexed"] and [hit["messageId"] for hit in found["hits"]] == [early]


async def test_a_long_message_is_marked_where_the_word_is(world: World) -> None:
    long = "filler words " * 4000 + "then a lantern at the end \N{FIRE}"
    await world.say(await world.add_thread(), "\N{FIRE} " + long)
    (hit,) = (await world.find("lantern"))["hits"]
    units = hit["snippet"].encode("utf-16-le")
    (match,) = hit["matches"]
    assert units[match["start"] * 2 : (match["start"] + match["length"]) * 2] == (
        "lantern".encode("utf-16-le")
    )
    assert len(hit["snippet"]) < 400
