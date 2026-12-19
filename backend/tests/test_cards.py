from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import asyncpg
import pytest
from test_mcp_postgres import _seed_execution

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.governance import JsonValue
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.threads.cards import Answer, card, words
from drover.threads.handoff import dotnet_json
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


def _policy(name: str, value: str) -> Policy:
    return Policy(DEFAULT.preset, dict(DEFAULT.values) | {name: value}, DEFAULT.terms)


def _table(rows: int, columns: int = 1, *, cell: str = "x") -> dict[str, object]:
    return {
        "kind": "table",
        "title": "Table",
        "columns": [f"Column {index}" for index in range(columns)],
        "rows": [[cell for _ in range(columns)] for _ in range(rows)],
    }


@pytest.mark.parametrize(
    ("rule", "maximum", "too_many", "unbounded"),
    (
        (
            "MaxCardReplies",
            "2",
            {"kind": "replies", "title": "Reply", "replies": ["A", "B", "C"]},
            {"kind": "replies", "title": "Reply", "replies": ["A", "B", "C", "D", "E"]},
        ),
        (
            "MaxCardChoices",
            "2",
            {"kind": "choices", "title": "Choose", "choices": ["A", "B", "C"]},
            {
                "kind": "choices",
                "title": "Choose",
                "choices": [str(index) for index in range(9)],
            },
        ),
        (
            "MaxCardFormFields",
            "1",
            {
                "kind": "form",
                "title": "Form",
                "fields": [
                    {"name": "one", "label": "One", "type": "text"},
                    {"name": "two", "label": "Two", "type": "text"},
                ],
            },
            {
                "kind": "form",
                "title": "Form",
                "fields": [
                    {"name": f"field_{index}", "label": str(index), "type": "text"}
                    for index in range(7)
                ],
            },
        ),
        (
            "MaxCardChecklistItems",
            "1",
            {
                "kind": "checklist",
                "title": "List",
                "items": [
                    {"label": "One", "state": "to_do"},
                    {"label": "Two", "state": "done"},
                ],
            },
            {
                "kind": "checklist",
                "title": "List",
                "items": [{"label": str(index), "state": "to_do"} for index in range(21)],
            },
        ),
        ("MaxCardTableColumns", "1", _table(1, 2), _table(1, 9)),
        ("MaxCardTableRows", "1", _table(2), _table(51)),
        (
            "MaxCardBoardFigures",
            "1",
            {
                "kind": "board",
                "title": "Board",
                "figures": [
                    {"value": "1", "label": "One"},
                    {"value": "2", "label": "Two"},
                ],
            },
            {
                "kind": "board",
                "title": "Board",
                "figures": [{"value": str(index), "label": str(index)} for index in range(5)],
            },
        ),
        (
            "MaxCardBoardStates",
            "1",
            {
                "kind": "board",
                "title": "Board",
                "figures": [{"value": "1", "label": "One"}],
                "states": [
                    {"label": "One", "state": "ok"},
                    {"label": "Two", "state": "unknown"},
                ],
            },
            {
                "kind": "board",
                "title": "Board",
                "figures": [{"value": "1", "label": "One"}],
                "states": [{"label": str(index), "state": "ok"} for index in range(7)],
            },
        ),
        (
            "MaxCardBoardRows",
            "1",
            {
                "kind": "board",
                "title": "Board",
                "figures": [{"value": "1", "label": "One"}],
                "rows": [{"label": "One"}, {"label": "Two"}],
            },
            {
                "kind": "board",
                "title": "Board",
                "figures": [{"value": "1", "label": "One"}],
                "rows": [{"label": str(index)} for index in range(9)],
            },
        ),
    ),
)
def test_every_card_collection_limit_and_no_limit(
    rule: str,
    maximum: str,
    too_many: dict[str, object],
    unbounded: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        card(too_many, _policy(rule, maximum))

    assert card(unbounded, _policy(rule, "No limit"))["kind"] == unbounded["kind"]


def test_card_byte_limit_and_no_limit() -> None:
    large = _table(50, 2, cell="x" * 200)

    with pytest.raises(ValueError):
        card(large, _policy("MaxCardBytes", "16384"))

    assert card(large, _policy("MaxCardBytes", "No limit"))["kind"] == "table"


def test_choice_field_uses_card_choice_limit_and_no_limit() -> None:
    def form(options: list[str]) -> dict[str, object]:
        return {
            "kind": "form",
            "title": "Form",
            "fields": [{"name": "choice", "label": "Choice", "type": "choice", "options": options}],
        }

    with pytest.raises(ValueError):
        card(form(["A", "B", "C"]), _policy("MaxCardChoices", "2"))

    result = card(form([str(index) for index in range(9)]), _policy("MaxCardChoices", "No limit"))
    fields = result["fields"]
    assert isinstance(fields, list) and len(fields[0]["options"]) == 9


async def test_cards_per_reply_limit_and_no_limit(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed_execution(database, Vault([b"c" * 32]))
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with claim.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='conversation.show'""",
            seed.bot,
        )
        await work.commit()

    limited = Governor(app_pool, claim, _policy("MaxCardsPerReply", "1"))
    tool = (await limited.prepare())[0][0]

    async def invoke(governor: Governor, model_call_id: str) -> ToolOutcome:
        return await governor.invoke(
            ToolCallRequest(
                str(seed.run),
                model_call_id,
                tool.tool_id,
                "conversation_show",
                {"kind": "replies", "title": "Continue?", "replies": ["Yes", "No"]},
                False,
            )
        )

    first = await invoke(limited, "card-one")
    refused = await invoke(limited, "card-two")
    unbounded = await invoke(
        Governor(app_pool, claim, _policy("MaxCardsPerReply", "No limit")), "card-three"
    )

    assert not first.is_error
    # ConversationCards.Write: the reference's sentence, with the limit in force.
    assert refused == ToolOutcome({"error": "A reply can show at most 1 cards."}, True)
    assert not unbounded.is_error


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


async def test_a_card_is_shown_whole_in_its_tool_completed_preview(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.Preview: a card is sent whole (it is already bounded, and a client cannot draw
    a card from half of its JSON), written as System.Text.Json writes it."""
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    c = Claim(seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user)
    async with c.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='conversation.show'""",
            seed.bot,
        )
        await work.commit()
    guard = Governor(app_pool, c)
    tool = (await guard.prepare())[0][0]
    choices: list[JsonValue] = [f"Choice {n} <{'é' * 40}>" for n in range(6)]
    result = await guard.invoke(
        ToolCallRequest(
            str(seed.run),
            "card",
            tool.tool_id,
            "conversation_show",
            {"kind": "choices", "title": "When?", "choices": choices},
            False,
        )
    )
    assert not result.is_error
    preview = json.loads(
        await database.fetchval(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.completed'", seed.run
        )
    )["preview"]
    assert len(preview) > 500
    assert preview == dotnet_json(result.result)
