"""HTTP contracts for bot-authored cards, quoted replies, and delegated work.

The unit checks in test_cards.py cover card limits and a few answer refusals. These
tests read the conversation the client actually gets: stored card JSON, answers written
from those options, stale or invalid answers, who may answer, and read-only navigation
of a handoff thread.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from test_event_parity_runs_postgres import _calls
from test_run_shaping_postgres import _chunks, _World, _world

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.threads.service import HANDOFF_READ_ONLY
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

_CHOICES: dict[str, object] = {
    "kind": "choices",
    "title": "Which report?",
    "choices": ["Sales", "Returns"],
}
_REPLIES: dict[str, object] = {
    "kind": "replies",
    "title": "Continue?",
    "replies": ["Yes", "No"],
}
_FORM: dict[str, object] = {
    "kind": "form",
    "title": "Book the room",
    "fields": [
        {"name": "day", "label": "Day", "type": "date", "required": True},
        {
            "name": "room",
            "label": "Room",
            "type": "choice",
            "options": ["Small", "Large"],
            "required": True,
        },
    ],
}
_TABLE: dict[str, object] = {
    "kind": "table",
    "title": "Open items",
    "columns": ["Item"],
    "rows": [["Desk"]],
}


def _script(*responses: Any) -> Any:
    left = list(responses)

    def answer(body: dict[str, Any]) -> Any:
        del body
        if left:
            return left.pop(0)
        return _chunks({"role": "assistant", "content": "Shown."}, "stop")

    return answer


async def _thread(world: _World) -> str:
    created = await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")
    assert created.status_code == 200, created.text
    return str(created.json()["id"])


async def _messages(client: httpx.AsyncClient, prefix: str, thread: str) -> list[dict[str, Any]]:
    response = await client.get(f"{prefix}/threads/{thread}/messages")
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list)
    return body


def _card_result(messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    for message in messages:
        for part in message["parts"]:
            if part["kind"] == "tool_result" and part.get("result"):
                stored = json.loads(part["result"])
                if isinstance(stored, dict) and stored.get("kind") in {
                    "choices",
                    "replies",
                    "form",
                    "table",
                    "checklist",
                    "board",
                }:
                    return str(part["toolCallId"]), stored
    raise AssertionError(messages)


def _answer_parts(message: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    kinds = [part["kind"] for part in message["parts"]]
    assert kinds == ["text", "answer"], message["parts"]
    text = message["parts"][0]["text"]
    answer = message["parts"][1]["answer"]
    assert isinstance(text, str) and isinstance(answer, dict)
    return text, answer


async def _drain(world: _World) -> None:
    runner = Runner(world.pool, Runtime(world.pool, world.vault).execute)
    while await runner.run_one():
        pass


async def _show(world: _World, thread: str, *cards: dict[str, object]) -> UUID:
    await _drain(world)
    world.reply[0] = _script(
        _calls(*((f"card-{index}", "conversation_show", card) for index, card in enumerate(cards)))
    )
    run = await world.run(thread, "Show the card.")
    assert (await world.status(run))["status"] == "completed"
    return run


async def _user_count(database: asyncpg.Connection, thread: str) -> int:
    count = await database.fetchval(
        "SELECT count(*) FROM messages WHERE thread_id=$1 AND role='user'", UUID(thread)
    )
    assert isinstance(count, int)
    return count


@asynccontextmanager
async def _member(
    world: _World, database: asyncpg.Connection, pool: DatabasePool
) -> AsyncIterator[httpx.AsyncClient]:
    member = await Accounts(pool).register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        world.space,
        member.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=create_app(pool, tickets, vault=world.vault),
        ),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", member)},
    ) as client:
        yield client


async def test_a_shown_card_and_a_quoted_reply_keep_their_wire_shapes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = await _thread(world)
        await _show(world, thread, _CHOICES)
        messages = await _messages(world.client, world.prefix, thread)
        call, stored = _card_result(messages)
        assert stored["kind"] == "choices"
        assert stored["title"] == "Which report?"
        assert stored["choices"] == ["Sales", "Returns"]
        assert stored["multiple"] is False
        assert stored["fallback"] == "Which report?\n1. Sales\n2. Returns\n3. Something else"
        tool_calls = [
            part
            for message in messages
            for part in message["parts"]
            if part["kind"] == "tool_call" and part["toolCallId"] == call
        ]
        assert tool_calls and tool_calls[0]["toolName"] == "conversation_show"
        exported = await world.client.get(f"{world.prefix}/threads/{thread}/export")
        assert exported.status_code == 200, exported.text
        assert "Which report?" in exported.text and "Something else" in exported.text

        asked = await database.fetchval(
            """SELECT id FROM messages WHERE thread_id=$1 AND role='user'
               ORDER BY position LIMIT 1""",
            UUID(thread),
        )

        async def quoted(body: dict[str, Any]) -> Any:
            called = [
                call.get("function", {}).get("name")
                for item in body["messages"]
                for call in item.get("tool_calls") or []
            ]
            if "conversation_reply_to" not in called:
                return _calls(("pick", "conversation_reply_to", {"message_id": str(asked)}))
            return _chunks({"role": "assistant", "content": "Quoted."}, "stop")

        world.reply[0] = quoted
        run = await world.run(thread, "Please answer that.")
        assert (await world.status(run))["status"] == "completed"
        replies = [
            message
            for message in await _messages(world.client, world.prefix, thread)
            if message["role"] == "assistant" and message["runId"] == str(run)
        ]
        quote = next(
            part for message in replies for part in message["parts"] if part["kind"] == "quote"
        )
        assert quote["quotedMessageId"] == str(asked)
        assert quote["text"]
        assert any(
            part["kind"] == "text" and part["text"] == "Quoted."
            for message in replies
            for part in message["parts"]
        )


async def test_the_server_writes_card_answers_from_the_stored_options(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = await _thread(world)
        path = f"{world.prefix}/threads/{thread}/messages"

        await _show(world, thread, _REPLIES)
        call, stored = _card_result(await _messages(world.client, world.prefix, thread))
        assert stored["replies"] == ["Yes", "No"]
        sent = await world.client.post(path, json={"answer": {"toolCallId": call, "choices": [1]}})
        assert sent.status_code == 202, sent.text
        text, answer = _answer_parts(sent.json()["message"])
        assert text == "No"
        assert answer == {
            "toolCallId": call,
            "choices": [1],
            "text": None,
            "values": None,
            "otherFields": None,
        }

        thread = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Choices"}
            )
        ).json()["id"]
        path = f"{world.prefix}/threads/{thread}/messages"
        await _show(world, thread, _CHOICES)
        call, stored = _card_result(await _messages(world.client, world.prefix, thread))
        chosen = await world.client.post(
            path, json={"answer": {"toolCallId": call, "choices": [0]}}
        )
        assert chosen.status_code == 202, chosen.text
        assert _answer_parts(chosen.json()["message"])[0] == stored["choices"][0]

        thread = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Something else"}
            )
        ).json()["id"]
        path = f"{world.prefix}/threads/{thread}/messages"
        await _show(world, thread, _CHOICES)
        call, _ = _card_result(await _messages(world.client, world.prefix, thread))
        other = await world.client.post(
            path, json={"answer": {"toolCallId": call, "text": "The appendix"}}
        )
        assert other.status_code == 202, other.text
        assert _answer_parts(other.json()["message"])[0] == "The appendix"

        thread = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Form"}
            )
        ).json()["id"]
        path = f"{world.prefix}/threads/{thread}/messages"
        await _show(world, thread, _FORM)
        call, stored = _card_result(await _messages(world.client, world.prefix, thread))
        filled = await world.client.post(
            path,
            json={
                "answer": {
                    "toolCallId": call,
                    "values": {"day": "2026-12-03", "room": "Later"},
                    "otherFields": ["room"],
                }
            },
        )
        assert filled.status_code == 202, filled.text
        words, form = _answer_parts(filled.json()["message"])
        assert words == "Day: 2026-12-03\nRoom: Later"
        assert form["values"] == {"day": "2026-12-03", "room": "Later"}
        assert form["otherFields"] == ["room"]
        listed = await _messages(world.client, world.prefix, thread)
        answered = next(
            message for message in listed if message["id"] == filled.json()["message"]["id"]
        )
        assert _answer_parts(answered)[0] == words
        assert stored["fields"][1]["options"] == ["Small", "Large"]


async def test_an_invalid_or_stale_card_answer_stores_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = await _thread(world)
        path = f"{world.prefix}/threads/{thread}/messages"
        await _show(world, thread, _CHOICES, _REPLIES)
        messages = await _messages(world.client, world.prefix, thread)
        cards = [
            (str(part["toolCallId"]), json.loads(part["result"]))
            for message in messages
            for part in message["parts"]
            if part["kind"] == "tool_result" and part.get("result")
        ]
        choices = next(call for call, stored in cards if stored.get("kind") == "choices")
        replies = next(call for call, stored in cards if stored.get("kind") == "replies")
        before = await _user_count(database, thread)

        refused = [
            {"answer": {"toolCallId": choices, "choices": [9]}},
            {"answer": {"toolCallId": choices, "choices": [0, 0]}},
            {"answer": {"toolCallId": replies, "choices": [0], "text": "Maybe"}},
            {"answer": {"toolCallId": replies, "choices": [0]}, "text": "No"},
            {"answer": {"toolCallId": str(uuid4()), "choices": [0]}},
        ]
        for body in refused:
            response = await world.client.post(path, json=body)
            assert response.status_code == 400, (body, response.text)
        assert await _user_count(database, thread) == before

        first = await world.client.post(
            path, json={"answer": {"toolCallId": choices, "choices": [1]}}
        )
        assert first.status_code == 202, first.text
        again = await world.client.post(
            path, json={"answer": {"toolCallId": choices, "choices": [0]}}
        )
        assert again.status_code == 409, again.text
        sibling = await world.client.post(
            path, json={"answer": {"toolCallId": replies, "choices": [0]}}
        )
        assert sibling.status_code == 202, sibling.text
        assert _answer_parts(sibling.json()["message"])[0] == "Yes"

        stale = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Moved on"}
            )
        ).json()["id"]
        await _show(world, stale, _CHOICES)
        call, _ = _card_result(await _messages(world.client, world.prefix, stale))
        typed = await world.client.post(
            f"{world.prefix}/threads/{stale}/messages", json={"text": "Never mind."}
        )
        assert typed.status_code == 202, typed.text
        closed = await world.client.post(
            f"{world.prefix}/threads/{stale}/messages",
            json={"answer": {"toolCallId": call, "choices": [0]}},
        )
        assert closed.status_code == 409, closed.text

        table = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Table"}
            )
        ).json()["id"]
        await _show(world, table, _TABLE)
        table_call, stored = _card_result(await _messages(world.client, world.prefix, table))
        assert stored["kind"] == "table"
        blocked = await world.client.post(
            f"{world.prefix}/threads/{table}/messages",
            json={"answer": {"toolCallId": table_call, "choices": [0]}},
        )
        assert blocked.status_code == 400, blocked.text

        other = (
            await world.client.post(
                f"{world.prefix}/bots/{world.bot}/threads", json={"title": "Other"}
            )
        ).json()["id"]
        crossed = await world.client.post(
            f"{world.prefix}/threads/{other}/messages",
            json={"answer": {"toolCallId": call, "choices": [0]}},
        )
        assert crossed.status_code == 400, crossed.text
        assert "does not belong to this conversation" in crossed.json()["title"]


async def test_only_the_run_principal_answers_a_card_and_others_cannot_see_a_private_one(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = await _thread(world)
        await _show(world, thread, _REPLIES)
        call, _ = _card_result(await _messages(world.client, world.prefix, thread))
        before = await _user_count(database, thread)
        async with _member(world, database, app_pool) as member:
            hidden = await member.get(f"{world.prefix}/threads/{thread}/messages")
            assert hidden.status_code == 404
            refused = await member.post(
                f"{world.prefix}/threads/{thread}/messages",
                json={"answer": {"toolCallId": call, "choices": [0]}},
            )
            assert refused.status_code == 404
            await database.execute(
                "UPDATE threads SET audience_user_id=$1 WHERE id=$2", UUID(int=0), UUID(thread)
            )
            visible = await _messages(member, world.prefix, thread)
            assert _card_result(visible)[0] == call
            denied = await member.post(
                f"{world.prefix}/threads/{thread}/messages",
                json={"answer": {"toolCallId": call, "choices": [0]}},
            )
            assert denied.status_code == 403, denied.text
            assert denied.json()["title"] == "Only Example can answer this."
            assert await _user_count(database, thread) == before
        accepted = await world.client.post(
            f"{world.prefix}/threads/{thread}/messages",
            json={"answer": {"toolCallId": call, "choices": [0]}},
        )
        assert accepted.status_code == 202, accepted.text
        assert _answer_parts(accepted.json()["message"])[0] == "Yes"


async def test_delegated_work_can_be_read_and_refuses_writes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1::uuid", world.bot
        )
        made = await world.client.post(
            world.prefix + "/bots",
            json={
                "name": "Helper",
                "instructions": "You do the handed work.",
                "modelConnectionId": str(connection),
                "model": "local-test",
                "parentBotId": world.bot,
            },
        )
        assert made.status_code in (200, 201), made.text
        child = made.json()["id"]
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               SELECT space_id,$1::uuid,id,'allow','current' FROM tools WHERE name='delegate'
               ON CONFLICT (space_id, bot_id, tool_id)
               DO UPDATE SET effect='allow', review_state='current'""",
            world.bot,
        )

        async def answer(body: dict[str, Any]) -> Any:
            system = " ".join(
                str(item.get("content")) for item in body["messages"] if item["role"] == "system"
            )
            if "You do the handed work." in system:
                return _chunks({"role": "assistant", "content": "Helper finished."}, "stop")
            if not any(item["role"] == "tool" for item in body["messages"]):
                return _calls(
                    (
                        "hand",
                        "delegate",
                        {"bot_id": child, "task": "Find the missing total."},
                    )
                )
            return _chunks({"role": "assistant", "content": "The helper answered."}, "stop")

        world.reply[0] = answer
        thread = await _thread(world)
        run = await world.run(thread, "Ask the helper.")
        assert (await world.status(run))["status"] == "completed", await world.status(run)
        child_run = await database.fetchrow(
            "SELECT id,thread_id,status FROM runs WHERE parent_run_id=$1", run
        )
        assert child_run is not None and child_run["status"] == "completed"
        work = str(child_run["thread_id"])

        inbox = await world.client.get(f"{world.prefix}/threads")
        assert inbox.status_code == 200, inbox.text
        listed = {row["id"] for row in inbox.json()}
        assert thread in listed
        assert work not in listed

        opened = await world.client.get(f"{world.prefix}/threads/{work}")
        assert opened.status_code == 200, opened.text
        assert opened.json()["id"] == work
        shown = await _messages(world.client, world.prefix, work)
        assert any(
            part.get("text") == "Find the missing total."
            for message in shown
            for part in message["parts"]
        )
        exported = await world.client.get(f"{world.prefix}/threads/{work}/export")
        assert exported.status_code == 200, exported.text
        assert "Find the missing total." in exported.text
        blocked = await world.client.post(
            f"{world.prefix}/threads/{work}/messages", json={"text": "Change the work."}
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["title"] == HANDOFF_READ_ONLY
        card = await world.client.post(
            f"{world.prefix}/threads/{work}/messages",
            json={"answer": {"toolCallId": str(uuid4()), "choices": [0]}},
        )
        assert card.status_code == 409, card.text
        assert card.json()["title"] == HANDOFF_READ_ONLY

        helper = (await world.client.put(f"{world.prefix}/bots/{child}/main-thread")).json()["id"]
        notes = await _messages(world.client, world.prefix, helper)
        handoff = next(
            part for message in notes for part in message["parts"] if part["kind"] == "handoff"
        )
        plain = next(
            part
            for message in notes
            if any(item["kind"] == "handoff" for item in message["parts"])
            for part in message["parts"]
            if part["kind"] == "text"
        )
        assert handoff["handoff"]["delegationThreadId"] == work
        assert handoff["handoff"]["childRunId"] == str(child_run["id"])
        assert handoff["handoff"]["fromBotName"] == "Sample"
        assert handoff["handoff"]["task"] == "Find the missing total."
        assert handoff["handoff"]["outcome"] == "done"
        assert handoff["handoff"]["answer"] == "Helper finished."
        assert handoff["handoff"]["answerCut"] is False
        assert plain["text"] == (
            "Sample asked: Find the missing total.\nDone.\nAnswer: Helper finished."
        )
        followed = await world.client.get(
            f"{world.prefix}/threads/{handoff['handoff']['delegationThreadId']}/messages"
        )
        assert followed.status_code == 200, followed.text
        sides = await world.client.get(f"{world.prefix}/bots/{child}/side-chats")
        assert sides.status_code == 200, sides.text
        assert work not in {chat["id"] for chat in sides.json()["chats"]}

        async with _member(world, database, app_pool) as member:
            assert (await member.get(f"{world.prefix}/threads/{work}")).status_code == 404
            assert (await member.get(f"{world.prefix}/threads/{helper}")).status_code == 404
