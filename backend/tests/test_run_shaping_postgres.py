"""A run's activity for what its model calls were given, against real PostgreSQL.

Ported from RunExecutor.cs (instructions.applied, memory_service_unavailable, step estimate) and
RunSession.cs (lookup tool calls have no tool_calls row and need no grant).
"""

import inspect
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.memory.honcho import Honcho
from drover.memory.provider import MemoryProvider, MemoryRefused
from drover.providers.openai_compatible import says_too_long
from drover.providers.transport import SecureTransport
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.feed import Facts, MemoryFeed, unavailable_reason
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime
from drover.worker.shaping import applied


class _Refusing(MemoryFeed):
    def __init__(self, pool: DatabasePool, provider: MemoryProvider, status: int) -> None:
        super().__init__(pool, provider)
        self.status = status
        self.calls = 0

    async def _recall(self, c: Claim) -> Facts | None:
        self.calls += 1
        raise MemoryRefused(self.status)


def _chunks(delta: dict[str, Any], finish: str) -> web.Response:
    chunks = [
        {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}},
    ]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return web.Response(text=body, content_type="text/event-stream")


async def _events(database: asyncpg.Connection, run: UUID, kind: str) -> list[dict[str, Any]]:
    rows = await database.fetch(
        "SELECT data FROM run_events WHERE run_id=$1 AND type=$2 ORDER BY seq", run, kind
    )
    return [json.loads(row["data"]) for row in rows]


type Reply = Callable[[dict[str, Any]], web.Response | Awaitable[web.Response]]


@dataclass
class _World:
    database: asyncpg.Connection
    pool: DatabasePool
    client: httpx.AsyncClient
    vault: Vault
    space: UUID
    prefix: str
    bot: str
    called: list[dict[str, Any]]
    reply: list[Reply]

    async def run(self, thread: str, text: str, memory: MemoryFeed | None = None) -> UUID:
        sent = await self.client.post(
            f"{self.prefix}/threads/{thread}/messages", json={"text": text}
        )
        assert sent.status_code == 202, sent.text
        runtime = Runtime(self.pool, self.vault)
        runtime.memory = memory
        assert await Runner(self.pool, runtime.execute).run_one()
        return UUID(sent.headers["location"].rsplit("/", 1)[1])

    async def status(self, run: UUID) -> asyncpg.Record:
        row = await self.database.fetchrow("SELECT status,error FROM runs WHERE id=$1", run)
        assert row is not None
        return row


@asynccontextmanager
async def _world(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    context: int | None = 64_000,
    key: str | None = None,
) -> AsyncIterator[_World]:
    provider = web.Application()
    called: list[dict[str, Any]] = []
    replies: list[Reply] = [lambda body: _chunks({"role": "assistant", "content": "Done"}, "stop")]

    async def models(request: web.Request) -> web.Response:
        return web.json_response({"data": [{"id": "local-test"}]})

    async def reply(request: web.Request) -> web.Response:
        body = await request.json()
        called.append(body)
        answered = replies[0](body)
        # A reply may act while the model "thinks", as a person sending a message meanwhile.
        return await answered if inspect.isawaitable(answered) else answered

    provider.router.add_get("/v1/models", models)
    provider.router.add_post("/v1/chat/completions", reply)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    prefix = f"/api/spaces/{space}"
    async with (
        TestServer(provider, host="127.0.0.1") as remote,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, vault=vault)),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", user)},
        ) as client,
    ):
        create = await client.post(
            prefix + "/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Loopback",
                "baseUrl": str(remote.make_url("/v1")),
                "apiKey": key or secrets.token_urlsafe(32),
            },
        )
        cid = create.json()["id"]
        await client.post(f"{prefix}/model-connections/{cid}/models/refresh")
        if context is not None:
            await database.execute(
                """UPDATE model_catalog SET capabilities=capabilities||jsonb_build_object(
                   'context_tokens',$1::int) WHERE model='local-test'""",
                context,
            )
        bot = (
            await client.post(
                prefix + "/bots",
                json={
                    "name": "Sample",
                    "instructions": "Be clear.",
                    "modelConnectionId": cid,
                    "model": "local-test",
                },
            )
        ).json()["id"]
        yield _World(database, app_pool, client, vault, space, prefix, bot, called, replies)


async def test_a_run_loads_ordered_space_instructions_and_the_default_style(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        saved = await world.client.put(
            world.prefix + "/instructions",
            json={
                "blocks": [
                    {"name": "Zulu", "text": "Start with the result."},
                    {"name": "Off", "text": "Skip this block.", "enabled": False},
                    {"name": "Alpha", "text": "Give one example."},
                ],
                "defaultStyle": "Prefer short paragraphs.",
            },
        )
        assert saved.status_code == 200, saved.text
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()
        run = await world.run(thread["id"], "Hi")
        assert await _events(database, run, "instructions.applied") == [
            {"blocks": ["Zulu", "Alpha"], "style": "space"}
        ]
        messages = json.dumps(world.called[0]["messages"])
        assert messages.index("Start with the result.") < messages.index("Give one example.")
        assert "Skip this block." not in messages
        assert "Prefer short paragraphs." in messages


async def test_a_run_records_what_it_was_given(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    def answer(body: dict[str, Any]) -> web.Response:
        offered = {t["function"]["name"] for t in body.get("tools") or []}
        answered = any(m.get("role") == "tool" for m in body["messages"])
        if "tool_result_read" in offered and not answered:
            call = {
                "index": 0,
                "id": "call-1",
                "type": "function",
                "function": {"name": "tool_result_read", "arguments": '{"id":"absent"}'},
            }
            return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
        return _chunks({"role": "assistant", "content": "Done"}, "stop")

    async with (
        _world(database, app_pool) as world,
        SecureTransport("https://example.invalid", allow_private_network=False) as transport,
    ):
        world.reply[0] = answer
        client, prefix, called = world.client, world.prefix, world.called
        await database.execute(
            """UPDATE bots SET run_limits='{"max_steps":2}' WHERE id=$1""", UUID(str(world.bot))
        )
        saved = await client.put(
            prefix + "/instructions",
            json={
                "blocks": [
                    {"name": "Tone", "text": "Be warm."},
                    {"name": "Off", "text": "Unused.", "enabled": False},
                ]
            },
        )
        assert saved.status_code == 200, saved.text
        assert (await client.put("/api/account/style", json={"text": "Short."})).status_code == 204
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        memory = _Refusing(app_pool, Honcho(transport), 401)
        run = await world.run(thread, "Hi", memory)

        assert (await world.status(run))["status"] == "completed"
        assert await _events(database, run, "instructions.applied") == [
            {"blocks": ["Tone"], "style": "person"}
        ]
        assert memory.calls == 1
        assert await _events(database, run, "memory_service_unavailable") == [
            {"provider": "honcho", "reason": "invalid_key"}
        ]
        # As the engine orders them: the memory notice, then what the execution was given.
        order = await database.fetch(
            """SELECT type FROM run_events WHERE run_id=$1
               AND type IN ('memory_service_unavailable','instructions.applied') ORDER BY seq""",
            run,
        )
        assert [row["type"] for row in order] == [
            "memory_service_unavailable",
            "instructions.applied",
        ]
        started = await _events(database, run, "step.started")
        assert started[0]["estimatedInputTokens"] > 0
        assert started[0]["shortened"] is False
        # The first call was answered by tool_result_read, which no governor sees: it has no
        # tool_calls row, and its activity is requested (allow) then completed, no started.
        assert len(called) == 2
        assert "model turns: 2 of 2" in json.dumps(called[0]["messages"])
        assert "model turns: 1 of 2" in json.dumps(called[1]["messages"])
        assert not called[1].get("tools")
        assert await database.fetchval("SELECT count(*) FROM tool_calls WHERE run_id=$1", run) == 0
        requested = await _events(database, run, "tool.requested")
        completed = await _events(database, run, "tool.completed")
        assert requested == [
            {
                "toolCallId": requested[0]["toolCallId"],
                "toolName": "tool_result_read",
                "title": "tool_result_read",
                "arguments": '{"id":"absent"}',
                "effect": "allow",
                "via": None,
            }
        ]
        assert completed[0]["toolCallId"] == requested[0]["toolCallId"]
        assert completed[0]["outcome"] == "failed" and completed[0]["isError"] is True
        assert completed[0]["durationMs"] == 0
        assert "No result with id" in completed[0]["preview"]
        assert await _events(database, run, "tool.started") == []
        kept = await database.fetch(
            "SELECT role,parts FROM messages WHERE run_id=$1 ORDER BY position", run
        )
        assert [row["role"] for row in kept] == ["assistant", "tool", "assistant"]
        call, result = (json.loads(row["parts"])[0] for row in kept[:2])
        assert call["tool_name"] == "tool_result_read" and call["call_id"] == "call-1"
        assert result["tool_call_id"] == call["tool_call_id"] == requested[0]["toolCallId"]
        assert result["is_error"] is True


def test_memory_failures_are_named_as_the_engine_names_them() -> None:
    assert [unavailable_reason(MemoryRefused(s)) for s in (401, 403, 402, 429, 500, 503, 400)] == [
        "invalid_key",
        "invalid_key",
        "out_of_credit",
        "retry_later",
        "unreachable",
        "unreachable",
        "rejected",
    ]
    assert unavailable_reason(ConnectionRefusedError()) == "unreachable"
    assert unavailable_reason(ValueError("Invalid memory response")) == "rejected"
    assert unavailable_reason(asyncpg.PostgresError()) == "failed"


def test_applied_names_blocks_and_whose_style() -> None:
    assert applied(["Tone"], "Short.", "Space") == applied(["Tone"], "Short.", None)
    assert applied([], None, "Space") is not None
    assert applied([], None, "Space").data == {"blocks": [], "style": "space"}  # type: ignore[union-attr]
    assert applied(["Tone"], None, None).data == {"blocks": ["Tone"], "style": None}  # type: ignore[union-attr]
    assert applied([], None, None) is None


@pytest.mark.parametrize("refuses_again", [False, True])
async def test_an_unknown_context_gets_one_shorter_retry_after_the_provider_refuses_it(
    database: asyncpg.Connection, app_pool: DatabasePool, refuses_again: bool
) -> None:
    """ContextCheckTests.cs, through the provider's own HTTP 400 answer."""
    long_answer = "x" * 8000
    async with _world(database, app_pool, context=None) as world:
        await database.execute(
            """UPDATE bots SET memory_settings=memory_settings||'{"keepRecentMessages":1}'::jsonb
               WHERE id=$1""",
            UUID(world.bot),
        )
        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": long_answer}, "stop")
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        assert (await world.status(await world.run(thread, "First")))["status"] == "completed"
        start = len(world.called)

        def answer(body: dict[str, Any]) -> web.Response:
            call = len(world.called) - start
            if call == 1 or (refuses_again and call == 2):
                return web.json_response(
                    {"error": {"code": "context_length_exceeded", "message": "Too long."}},
                    status=400,
                )
            return _chunks({"role": "assistant", "content": "Finished."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "Continue")

        requests = world.called[start:]
        assert len(requests) == 2
        assert len(json.dumps(requests[1]["messages"])) < len(json.dumps(requests[0]["messages"]))
        assert long_answer in json.dumps(requests[0]["messages"])
        assert long_answer not in json.dumps(requests[1]["messages"])
        state = await world.status(run)
        assert state["status"] == ("failed" if refuses_again else "completed")
        if refuses_again:
            assert json.loads(state["error"])["code"] == "context_too_long"
        texts = await database.fetch(
            "SELECT parts FROM messages WHERE thread_id=$1 AND role='assistant'", UUID(thread)
        )
        assert any(long_answer in row["parts"] for row in texts)


async def test_a_single_oversized_message_is_refused_before_the_provider_is_called(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool, context=2048) as world:
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "x" * 10_000)

        state = await world.status(run)
        assert state["status"] == "failed"
        assert json.loads(state["error"])["code"] == "context_too_long"
        assert world.called == []


def test_a_provider_answer_says_too_long_as_the_engine_reads_it() -> None:
    assert says_too_long(400, b'{"error":{"code":"context_length_exceeded"}}')
    assert says_too_long(400, {"error": "This model's maximum context length is 8192 tokens."})
    assert says_too_long(400, b'{"error":"Prompt is too long"}')
    assert not says_too_long(413, b'{"error":{"code":"context_length_exceeded"}}')
    assert not says_too_long(400, b'{"error":{"code":"invalid_value"}}')
    assert not says_too_long(400, b"not json")


async def test_past_thirty_tools_an_unlisted_tool_is_called_through_tools_use(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolLookupProofs.cs through the worker: the split, the groups, `via` and the gate."""
    async with _world(database, app_pool) as world:
        bot = UUID(world.bot)
        connection = uuid4()
        await database.execute(
            """INSERT INTO tool_connections(id,space_id,name,slug,url,transport,auth_kind,
                 credential_scope,trust,status,protocol_mode)
               VALUES($1,$2,'Sample CRM','crm','https://tools.example.test','streamable_http',
                 'none','space','trusted','ready','automatic')""",
            connection,
            world.space,
        )
        tools = [uuid4() for _ in range(24)]
        await database.executemany(
            """INSERT INTO tools(id,space_id,source_kind,tool_connection_id,name,title,description,
                 input_schema,definition_hash,sensitivity,state,first_seen_at,last_seen_at)
               VALUES($1,$2,'mcp',$3,$4,$4,$5,'{"type":"object"}'::jsonb,$6,'read','available',
                 now(),now())""",
            [
                (tool, world.space, connection, f"deal_{i}", f"Changes deal stage {i}.", f"h{i}")
                for i, tool in enumerate(tools)
            ],
        )
        await database.executemany(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               VALUES($1,$2,$3,'ask','current')""",
            [(world.space, bot, tool) for tool in tools],
        )
        crm = {f"crm__deal_{i}" for i in range(len(tools))}
        chosen: list[str] = []

        def answer(body: dict[str, Any]) -> web.Response:
            offered = {t["function"]["name"]: t["function"] for t in body.get("tools") or []}
            unlisted = sorted(crm - set(offered))
            chosen.append(unlisted[0])
            call = {
                "index": 0,
                "id": "call-1",
                "type": "function",
                "function": {
                    "name": "tools_use",
                    "arguments": json.dumps({"name": unlisted[0], "arguments": {}}),
                },
            }
            return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")

        world.reply[0] = answer
        thread = (await world.client.put(f"{world.prefix}/bots/{bot}/main-thread")).json()["id"]
        run = await world.run(thread, "Move the deal")

        offered = {t["function"]["name"]: t["function"] for t in world.called[0]["tools"]}
        # Built-in tools stay listed. Past the direct limit the rest of a connection's tools
        # sit behind tools_find and tools_use.
        assert len(set(offered) - {"tools_find", "tools_use", "tool_result_read"}) == 35
        assert {"ask_bot_to_look_up", "plan_look_again", "conversation_request_input"} <= set(
            offered
        )
        assert {"tools_find", "tools_use"} <= set(offered)
        assert "Sample CRM (" in offered["tools_find"]["description"]
        assert chosen and chosen[0] not in offered
        # The call meets the gate as the real tool: it asks, and its activity names the real
        # tool and says how the model reached it.
        assert (await world.status(run))["status"] == "waiting"
        requested = await _events(database, run, "tool.requested")
        assert [(r["toolName"], r["effect"], r["via"]) for r in requested] == [
            (chosen[0].removeprefix("crm__"), "ask", "tools.use")
        ]
        row = await database.fetchrow(
            "SELECT tool_name,status,model_call_id FROM tool_calls WHERE run_id=$1", run
        )
        assert row is not None
        # The row keeps the name the model was given (ToolNames.ForConnection), the event the
        # tool's own (RunSession.RequestTool: tool.Tool.Name).
        assert (row["tool_name"], row["status"], row["model_call_id"]) == (
            chosen[0],
            "pending_approval",
            "call-1",
        )


@pytest.mark.parametrize(
    ("status", "headers", "code", "calls"),
    [
        (401, {}, "invalid_key", 1),
        (402, {}, "out_of_credit", 1),
        (429, {"Retry-After": "0"}, "retry_later", 4),
        (503, {}, "unreachable", 1),
        (422, {}, "rejected", 1),
    ],
)
async def test_a_provider_failure_is_the_runs_error_in_the_engines_codes(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    status: int,
    headers: dict[str, str],
    code: str,
    calls: int,
) -> None:
    async with _world(database, app_pool) as world:
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        world.reply[0] = lambda body: web.json_response(
            {"error": {"message": "the person's private prompt", "code": "private"}},
            status=status,
            headers=headers,
        )

        run = await world.run(thread, "Hello")

        state = await world.status(run)
        error = json.loads(state["error"])
        assert state["status"] == "failed"
        assert error["code"] == code
        assert "private prompt" not in error["message"]
        assert len(world.called) == calls


@pytest.mark.parametrize("through", ["tool_call", "lookup", "mention"])
async def test_the_worker_removes_the_runs_own_key_wherever_a_real_run_shows_it(
    database: asyncpg.Connection, app_pool: DatabasePool, through: str
) -> None:
    """RunExecutor builds the session's Redactor with the run's own key: a tool call's arguments
    and a mention's task, title and quoted reading never hold it, only the mark. A lookup call,
    which no governor sees, is redacted by RunSession too: its requested arguments
    (RequestTool), its preview (Preview) and its kept call (WithRedactedArguments)."""
    key = secrets.token_urlsafe(32)
    async with _world(database, app_pool, key=key) as world:
        bot = UUID(world.bot)
        thread = (await world.client.put(f"{world.prefix}/bots/{bot}/main-thread")).json()["id"]
        if through == "tool_call":
            asked: list[int] = []

            def answer(body: dict[str, Any]) -> web.Response:
                asked.append(1)
                if len(asked) > 1:
                    return _chunks({"role": "assistant", "content": "Done"}, "stop")
                call = {
                    "index": 0,
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "time_now",
                        "arguments": json.dumps({"time_zone": f"Zone {key}"}),
                    },
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")

            world.reply[0] = answer
            run = await world.run(thread, "What time is it?")
            arguments = await database.fetchval(
                "SELECT arguments::text FROM tool_calls WHERE run_id=$1", run
            )
            assert arguments is not None and "Zone [redacted]" in arguments
        elif through == "lookup":
            looked: list[int] = []

            def look(body: dict[str, Any]) -> web.Response:
                looked.append(1)
                if len(looked) > 1:
                    return _chunks({"role": "assistant", "content": "Done"}, "stop")
                call = {
                    "index": 0,
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "tool_result_read",
                        "arguments": json.dumps({"id": f"absent {key}"}),
                    },
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")

            world.reply[0] = look
            run = await world.run(thread, "Read it")
            completed = await _events(database, run, "tool.completed")
            # Preview(result): the error object as System.Text.Json writes it, redacted.
            assert completed[0]["preview"].startswith(
                '{"error":"No result with id \\u0022absent [redacted]\\u0022'
            )
            requested = await _events(database, run, "tool.requested")
            assert requested[0]["arguments"] == '{"id":"absent [redacted]"}'
            kept = await database.fetchval(
                "SELECT parts::text FROM messages WHERE run_id=$1 AND role='assistant'"
                " ORDER BY position LIMIT 1",
                run,
            )
            assert key not in kept and "absent [redacted]" in kept
        else:
            helper = (
                await world.client.post(
                    world.prefix + "/bots",
                    json={
                        "name": "Helper",
                        "instructions": "Help.",
                        "modelConnectionId": str(
                            await database.fetchval(
                                "SELECT model_connection_id FROM bots WHERE id=$1", bot
                            )
                        ),
                        "model": "local-test",
                    },
                )
            ).json()["id"]
            sent = await world.client.post(
                f"{world.prefix}/threads/{thread}/messages", json={"text": "Ask"}
            )
            assert sent.status_code == 202, sent.text
            run = UUID(sent.headers["location"].rsplit("/", 1)[1])
            await database.execute(
                """UPDATE messages SET parts=$2::jsonb
                    WHERE id=(SELECT trigger_message_id FROM runs WHERE id=$1)""",
                run,
                json.dumps(
                    [
                        {"type": "text", "text": f"Ask about {key} "},
                        {"type": "bot_mention", "bot_id": helper, "bot_name": "Helper"},
                    ]
                ),
            )
            assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
            child = await database.fetchrow(
                """SELECT t.title,m.parts::text parts FROM runs r JOIN threads t ON t.id=r.thread_id
                   JOIN messages m ON m.run_id=r.id AND m.role='user' WHERE r.parent_run_id=$1""",
                run,
            )
            assert child is not None
            assert child["title"] == "Ask about [redacted] @Helper"
            assert key not in child["parts"] and "[redacted]" in child["parts"]
        shown = await database.fetch("SELECT data::text FROM run_events WHERE root_run_id=$1", run)
        assert shown and not [row for row in shown if key in row["data"]]
        assert key not in (
            await database.fetchval(
                "SELECT coalesce(string_agg(arguments::text,''),'') FROM tool_calls WHERE run_id=$1",
                run,
            )
        )
