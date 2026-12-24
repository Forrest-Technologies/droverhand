"""conversation_search against real PostgreSQL (ConversationTools.cs)."""

import json
from typing import Any, cast
from uuid import uuid4

import asyncpg
import pytest
from test_image_tool import _seed

from drover.agents import ToolCallRequest
from drover.data import DatabasePool
from drover.worker import conversations
from drover.worker.ledger import Claim


def _text(text: str | None) -> dict[str, object]:
    return {"type": "text", "text": text}


async def _keep(
    database: asyncpg.Connection, c: Claim, position: int, role: str, *parts: object, **more: Any
) -> None:
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,
               author_bot_id,parts,withheld)
           VALUES($1,$2,$3,$4,$5,$6::varchar,CASE WHEN $6='user' THEN $3::uuid END,
               CASE WHEN $6<>'user' THEN $7::uuid END,$8::jsonb,$9)""",
        uuid4(),
        c.space,
        c.user,
        c.thread,
        position,
        role,
        c.bot,
        json.dumps(parts),
        more.get("withheld", False),
    )


async def _search(pool: DatabasePool, c: Claim, source: Any, **arguments: Any) -> dict[str, Any]:
    request = ToolCallRequest(
        str(c.run), "call", str(uuid4()), "conversation_search", arguments, True
    )
    async with c.begin(pool) as work:
        outcome = await conversations.conversation(work, c, request, source)
        await work.commit()
    assert isinstance(outcome.result, dict) and not outcome.is_error, outcome.result
    return cast("dict[str, Any]", outcome.result)


async def test_search_finds_every_word_in_the_newest_messages_first(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, _, source, _ = await _seed(database)
    await database.execute("UPDATE messages SET position=100 WHERE id=$1", source)
    await _keep(database, c, 1, "user", _text("The Budget is 100% ready"))
    await _keep(database, c, 2, "assistant", _text("Only the budget"))
    await _keep(database, c, 3, "assistant", _text("Ready when"), _text("the budget is"))
    await _keep(database, c, 4, "user", _text("budget 1000 ready"), withheld=True)
    await _keep(database, c, 5, "user", _text(r"a_b c\d"))
    await _keep(database, c, 6, "user", _text("axb c-d"))
    await _keep(
        database, c, 7, "user", {"type": "image", "file_id": str(uuid4()), "name": "Budget"}
    )
    await _keep(database, c, 8, "user", _text("crème budget"))

    async def found(query: str, **more: Any) -> tuple[list[int], bool, int | None]:
        value = await _search(app_pool, c, source, query=query, **more)
        positions = [hit["position"] for hit in value["results"]]
        return positions, value["more"], value["searched_back_to"]

    # Words match in any case, order and part, and a message the person took back is not searched.
    assert await found("BUDGET ready") == ([3, 1], False, 1)
    # The characters LIKE reads as patterns are ordinary letters of a word.
    assert await found("100%") == ([1], False, 1)
    assert await found("a_b") == ([5], False, 1)
    assert await found("c\\d") == ([5], False, 1)
    # A word outside ASCII is matched together with the others.
    assert await found("budget crème") == ([8], False, 1)
    assert await found("nowhere") == ([], False, 1)
    # A page of matches says where to go on from, and nothing older is repeated or missed.
    assert await found("budget", max_results=2) == ([8, 3], True, 3)
    assert await found("budget", max_results=2, before=3) == ([2, 1], False, 1)

    # Only the newest messages are searched, and the answer says so when older ones remain.
    monkeypatch.setattr(conversations, "_WINDOW", 3)
    assert await found("ready") == ([], True, 6)
    assert await found("ready", before=6) == ([3], True, 2)
    assert await found("ready", before=2) == ([1], False, 1)
    assert await found("ready", before=1) == ([], False, None)


async def test_searching_tool_results_survives_one_without_text(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, source, _ = await _seed(database)
    await database.execute("UPDATE messages SET position=100 WHERE id=$1", source)
    result = {"type": "tool_result", "tool_call_id": str(uuid4())}
    await _keep(database, c, 1, "tool", {**result, "result": "forecast: rain"})
    await _keep(database, c, 2, "tool", {**result, "result": None})
    await _keep(database, c, 3, "assistant", _text(None))
    found = await _search(app_pool, c, source, query="rain", include_tool_results=True)
    assert [hit["position"] for hit in found["results"]] == [1]
    # A result came from outside, so a run that reads one is treated as having read it.
    assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", c.run)
    assert (await _search(app_pool, c, source, query="rain"))["results"] == []


async def test_a_bot_reads_and_finds_the_names_a_person_mentioned(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, source, _ = await _seed(database)
    await database.execute("UPDATE messages SET position=100 WHERE id=$1", source)
    skill = {
        "type": "skill_reference",
        "skill_id": str(uuid4()),
        "name": "weekly-report",
        "document": "Add up the invoices.",
    }
    painter = {"type": "bot_mention", "bot_id": str(c.bot), "bot_name": "Painter"}
    await _keep(database, c, 1, "user", _text("Use"), skill, _text("for March"))
    await _keep(database, c, 2, "user", painter)
    await _keep(database, c, 3, "user", skill)

    async def found(query: str) -> list[int]:
        return [
            hit["position"] for hit in (await _search(app_pool, c, source, query=query))["results"]
        ]

    assert await found("@weekly-report") == [3, 1]
    assert await found("weekly-report march") == [1]
    assert await found("painter") == [2]
    # A skill's steps are not words the person said.
    assert await found("invoices") == []

    request = ToolCallRequest(str(c.run), "call", str(uuid4()), "conversation_read", {}, True)
    async with c.begin(app_pool) as work:
        outcome = await conversations.conversation(work, c, request, source)
    messages = cast("dict[str, Any]", outcome.result)["messages"]
    assert {m["position"]: m["text"] for m in messages if m["position"] < 4} == {
        1: "Use\n@weekly-report\nfor March",
        2: "@Painter",
        3: "@weekly-report",
    }
