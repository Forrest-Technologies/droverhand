from __future__ import annotations

import asyncio
from uuid import uuid4

import asyncpg
import pytest
from test_mcp_postgres import _seed_execution

from drover.agents import ToolCallRequest
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import DEFAULT
from drover.threads.cards import Answer, card, words
from drover.threads.service import Threads
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


def test_card_data_and_untrusted_answers() -> None:
    form = card(
        {
            "kind": "form",
            "title": "How many?",
            "fields": [
                {
                    "type": "number",
                    "label": "Count",
                    "name": "quantity",
                    "min": 1,
                    "max": 3,
                    "required": True,
                }
            ],
        },
        DEFAULT,
    )
    assert words(form, Answer(toolCallId=uuid4(), values={"quantity": "2"})) == "Count: 2"
    for value in ["NaN", "0", "4", "1\n", "1e2222"]:
        with pytest.raises(ValueError):
            words(form, Answer(toolCallId=uuid4(), values={"quantity": value}))
    for raw in [
        {"kind": "replies", "title": "x", "replies": ["One", "one"]},
        {
            "kind": "board",
            "title": "x",
            "figures": [{"value": "1", "label": "Cost"}],
            "rows": [{"label": "Read", "link": "https://user@evil.test"}],
        },
        {
            "kind": "form",
            "title": "x",
            "fields": [{"name": "p", "label": "Password", "type": "text"}],
        },
    ]:
        with pytest.raises(ValueError):
            assert isinstance(raw, dict)
            card(raw, DEFAULT)


async def test_duplicate_card_answers_serialize(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    c = Claim(seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user)
    async with c.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name IN ('conversation.show','conversation.reply_to')""",
            seed.bot,
        )
        await work.commit()
    guard = Governor(app_pool, c)
    tools = {t.name: t for t in (await guard.prepare())[0]}
    result = await guard.invoke(
        ToolCallRequest(
            str(seed.run),
            "card",
            tools["conversation_show"].tool_id,
            "conversation_show",
            {"kind": "choices", "title": "When?", "choices": ["Today", "Tomorrow"]},
            False,
        )
    )
    assert isinstance(result.result, dict) and "Tomorrow" in str(result.result["fallback"])
    call = await database.fetchval("SELECT id FROM tool_calls WHERE model_call_id='card'")
    answer = Answer(toolCallId=call, choices=[1])
    service = Threads(app_pool, seed.space, seed.user)
    with pytest.raises(Problem) as bad:
        await service.send(seed.thread, "spoofed", False, answer=answer)
    assert bad.value.status == 400
    results = await asyncio.gather(
        *(service.send(seed.thread, "", False, answer=answer) for _ in range(2)),
        return_exceptions=True,
    )
    assert sorted(r.status if isinstance(r, Problem) else 200 for r in results) == [200, 409], (
        results
    )
    non_errors = [r for r in results if not isinstance(r, BaseException)]
    assert len(non_errors) == 1, results
    message = await database.fetchval("SELECT parts->0->>'text' FROM messages WHERE role='user'")
    assert message == "Tomorrow"
    page = await guard.invoke(
        ToolCallRequest(
            str(seed.run),
            "reply",
            tools["conversation_reply_to"].tool_id,
            "conversation_reply_to",
            {},
            False,
        )
    )
    assert not page.is_error
