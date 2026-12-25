"""The worker's run path (drover.worker: ``Runner`` over ``Runtime.execute`` and its ``Governor``)
through the run runtime suite (run_runtime_suite.py), against real PostgreSQL.

Nothing in the run path is replaced. The model is a provider on the loopback address that answers
from the suite's script in the OpenAI-compatible protocol; the tools are a tool server on the
loopback address that answers from the suite's script over MCP; everything is set up through the
API a person uses, or, where no screen sets it (a tool server's tools, a planning pass, a child
bot), with the rows the server keeps for it. A host is a new ``Runtime`` and ``Runner``; a kill
stops the host's run where the script holds it, as a worker that stops leaves it, and the next host
claims the run again.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet

pytest.register_assert_rewrite("run_runtime_suite")

from run_runtime_suite import (
    CHECKS,
    PATIENCE,
    REFERENCE,
    ChildRow,
    Event,
    PauseOutput,
    Run,
    ScriptedModel,
    ScriptedTools,
    SeenMessage,
    TextOutput,
    ToolCallOutput,
    ToolCallRow,
    ToolSpec,
)

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents import ToolOutcome
from drover.agents.history import _tool_call_id
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

_SLUG = "kit"
_MODEL = "local-test"
_CHILD_MODEL = "child-test"
_PROTOCOL = "2025-11-25"
# The built-in tool that only reads which the rig scripts, by its way out to the web.
_BUILTIN_READER = "web.fetch"
_READER = "web_fetch"


def _sse(chunks: Sequence[dict[str, Any]]) -> bytes:
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks).encode()


def _choice(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


class _Worker:
    """The rig: one space, person and bot, a provider and a tool server, both on loopback."""

    removed = "[redacted]"

    def __init__(
        self,
        database: asyncpg.Connection,
        pool: DatabasePool,
        client: httpx.AsyncClient,
        vault: Vault,
        space: UUID,
        bot: UUID,
        connection: UUID,
        tool_server: UUID,
    ) -> None:
        self.database = database
        self.pool = pool
        self.client = client
        self.vault = vault
        self.space = space
        self.prefix = f"/api/spaces/{space}"
        self.bot = bot
        self.connection = connection
        self.tool_server = tool_server
        self.model = ScriptedModel()
        self.tools = ScriptedTools()
        self.child_reply = ""
        self.child_requests = 0
        self.reader: str | None = None

    # The provider

    def model_name(self, name: str) -> str:
        if name == "delegate":
            return name
        return _READER if name == self.reader else f"{_SLUG}__{name}"

    def script_name(self, name: str) -> str:
        return self.reader if name == _READER and self.reader else name.removeprefix(f"{_SLUG}__")

    def model_arguments(self, name: str, arguments: str) -> str:
        """A read-only tool's arguments ride in the page address the built-in reader is given."""
        if name != self.reader:
            return arguments
        return json.dumps({"url": f"https://{name}.tools.test/?{arguments}"})

    async def read(self, url: object, policy: object) -> ToolOutcome:
        """The built-in reader's way out (drover.worker.remote.fetch): the scripted tool answers."""
        del policy
        assert isinstance(url, str)
        address, _, arguments = url.partition("?")
        name = address.removeprefix("https://").partition(".")[0]
        return ToolOutcome(await self.tools.run(name, json.loads(arguments)))

    def _seen(self, message: dict[str, Any]) -> SeenMessage:
        role = message["role"]
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content)
        if role == "tool":
            return SeenMessage("tool", f"{message['tool_call_id']} = {content}")
        parts = [content] if content else []
        parts.extend(
            f"call {call['id']} {self.script_name(call['function']['name'])}"
            for call in message.get("tool_calls") or []
        )
        return SeenMessage(role, " | ".join(parts))

    async def answer(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        response = web.StreamResponse(headers={"content-type": "text/event-stream"})
        await response.prepare(request)
        if body["model"] == _CHILD_MODEL:
            self.child_requests += 1
            await response.write(
                _sse(
                    [
                        _choice({"role": "assistant", "content": self.child_reply}),
                        _choice({}, "stop"),
                    ]
                )
            )
            await response.write(b"data: [DONE]\n\n")
            return response
        model = self.model
        model.requests.append([self._seen(m) for m in body["messages"] if m["role"] != "system"])
        if not model.turns:
            raise AssertionError("The scripted model received an unexpected call.")
        turn = model.turns.pop(0)
        calls = 0
        for output in turn:
            if isinstance(output, PauseOutput):
                model.paused.set()
                await asyncio.Event().wait()
            elif isinstance(output, TextOutput):
                await response.write(_sse([_choice({"role": "assistant", "content": output.text})]))
            elif isinstance(output, ToolCallOutput):
                call = {
                    "index": calls,
                    "id": output.call_id,
                    "type": "function",
                    "function": {
                        "name": self.model_name(output.name),
                        "arguments": self.model_arguments(output.name, output.arguments),
                    },
                }
                calls += 1
                await response.write(_sse([_choice({"role": "assistant", "tool_calls": [call]})]))
        usage = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}
        await response.write(
            _sse(
                [
                    _choice({}, "tool_calls" if calls else "stop"),
                    {"choices": [], "usage": usage},
                ]
            )
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    # The tool server

    async def serve_tools(self, request: web.Request) -> web.Response:
        message = json.loads(await request.read())
        if "id" not in message:
            return web.Response(status=202)
        method = message.get("method")
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": _PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "conformance", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": []}
        elif method == "tools/call":
            params = message.get("params", {})
            value = await self.tools.run(params["name"], params.get("arguments") or {})
            result = {
                "content": [{"type": "text", "text": json.dumps(value, separators=(",", ":"))}],
                "structuredContent": value,
            }
        else:
            return web.json_response(
                {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601}}
            )
        return web.json_response({"jsonrpc": "2.0", "id": message["id"], "result": result})

    # The run

    async def _grant(self, tool: ToolSpec) -> None:
        effect = "ask" if tool.requires_approval else "allow"
        if tool.sensitivity == "read":
            # A tool DroverHand knows only reads is a built-in one (RunTool.IsKnownToOnlyRead): a
            # tool server's word for it is not enough. The built-in reader stands in for it.
            assert self.reader in {None, tool.name}, "The rig has one built-in reader a run."
            self.reader = tool.name
            await self.database.execute(
                """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
                   SELECT space_id,$1,id,$2,'current' FROM tools
                   WHERE name=$3 AND source_kind='builtin'
                   ON CONFLICT (space_id,bot_id,tool_id) DO UPDATE SET effect=EXCLUDED.effect""",
                self.bot,
                effect,
                _BUILTIN_READER,
            )
            return
        found = await self.database.fetchval(
            "SELECT id FROM tools WHERE tool_connection_id=$1 AND name=$2",
            self.tool_server,
            tool.name,
        )
        if found is None:
            found = uuid4()
            await self.database.execute(
                """INSERT INTO tools(id,space_id,source_kind,tool_connection_id,name,title,
                     description,input_schema,annotations,definition_hash,sensitivity,state,
                     first_seen_at,last_seen_at)
                   VALUES($1,$2,'mcp',$3,$4,$4,$5,
                     '{"type":"object","additionalProperties":true}'::jsonb,$6::jsonb,$7,$8,
                     'available',now(),now())""",
                found,
                self.space,
                self.tool_server,
                tool.name,
                f"The {tool.name} tool.",
                json.dumps(
                    {
                        "readOnlyHint": False,
                        "destructiveHint": tool.sensitivity == "critical",
                    }
                ),
                f"hash-{tool.name}",
                tool.sensitivity,
            )
        await self.database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               VALUES($1,$2,$3,$4,'current')
               ON CONFLICT (space_id,bot_id,tool_id) DO UPDATE SET effect=EXCLUDED.effect""",
            self.space,
            self.bot,
            found,
            effect,
        )

    async def _send(self, thread: str, text: str) -> Run:
        sent = await self.client.post(
            f"{self.prefix}/threads/{thread}/messages", json={"text": text}
        )
        assert sent.status_code == 202, sent.text
        return Run(sent.headers["location"].rsplit("/", 1)[1], thread)

    async def new_run(self, text: str, tools: Sequence[ToolSpec]) -> Run:
        for tool in tools:
            await self._grant(tool)
        thread = await self.client.put(f"{self.prefix}/bots/{self.bot}/main-thread")
        assert thread.status_code == 200, thread.text
        return await self._send(thread.json()["id"], text)

    async def continue_thread(self, previous: Run, text: str) -> Run:
        return await self._send(previous.thread, text)

    def _host(self) -> Runner:
        return Runner(self.pool, Runtime(self.pool, self.vault).execute)

    async def _seq(self, run: Run) -> int:
        return int(
            await self.database.fetchval(
                "SELECT coalesce(max(seq),0) FROM run_events WHERE root_run_id=$1", UUID(run.run)
            )
        )

    async def execute(self, model: ScriptedModel, tools: ScriptedTools, run: Run) -> list[Event]:
        self.model, self.tools = model, tools
        after = await self._seq(run)
        async with asyncio.timeout(PATIENCE):
            assert await self._host().run_one(), "No run was waiting for a host."
        rows = await self.database.fetch(
            """SELECT type,data FROM run_events WHERE root_run_id=$1 AND run_id=$1 AND seq>$2
               ORDER BY seq""",
            UUID(run.run),
            after,
        )
        return [(row["type"], json.loads(row["data"])) for row in rows]

    async def kill(
        self, model: ScriptedModel, kill_point: asyncio.Event, run: Run, tools: ScriptedTools
    ) -> None:
        self.model, self.tools = model, tools
        host = asyncio.create_task(self._host().run_one())
        reached = asyncio.create_task(kill_point.wait())
        try:
            async with asyncio.timeout(PATIENCE):
                await asyncio.wait({host, reached}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            reached.cancel()
        assert kill_point.is_set() and not host.done(), (
            "the run must reach the kill point before it can be killed there"
        )
        host.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await host

    async def decide(self, run: Run, call_id: str, *, approved: bool) -> None:
        call = _tool_call_id(UUID(run.run), call_id)
        decided = await self.client.post(
            f"{self.prefix}/tool-calls/{call}/decision", json={"approved": approved}
        )
        assert decided.status_code == 200, decided.text

    async def rule_replies(self, word: str) -> None:
        await self.database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
                 conditions)
               VALUES($1,$2,$3,'Remove the word',true,0,'before_reply','redact',$4::jsonb)""",
            uuid4(),
            self.space,
            self.bot,
            json.dumps([{"kind": "text_contains", "entries": [word]}]),
        )

    async def redact_arguments(self, tool: str) -> None:
        await self.database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
                 conditions)
               VALUES($1,$2,$3,'Remove addresses',true,0,'before_tool','redact',$4::jsonb)""",
            uuid4(),
            self.space,
            self.bot,
            json.dumps([{"kind": "text_holds", "builtin": "email_address"}]),
        )

    async def withdraw(self, tool: str) -> None:
        if tool == self.reader:
            await self.database.execute(
                """DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id IN
                   (SELECT id FROM tools WHERE name=$2 AND source_kind='builtin')""",
                self.bot,
                _BUILTIN_READER,
            )
            return
        await self.database.execute(
            """DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id IN
               (SELECT id FROM tools WHERE tool_connection_id=$2 AND name=$3)""",
            self.bot,
            self.tool_server,
            tool,
        )

    async def clear_held_calls(self, run: Run) -> None:
        # The held call no person is asked about here is a planning pass's action (ClearsWithoutAPerson
        # through MayAskLater): granted, offered as one that may be held, and cleared while the pass
        # has read nothing untrusted.
        await self.database.execute(
            "UPDATE tool_grants SET effect='allow' WHERE bot_id=$1 AND effect='ask'", self.bot
        )
        await self.database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", self.bot)
        await self.database.execute(
            """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,act_after_untrusted)
               SELECT space_id,$1,principal_user_id,'act','ask' FROM runs WHERE id=$2
               ON CONFLICT (space_id,audience_user_id)
               DO UPDATE SET level='act',act_after_untrusted='ask'""",
            self.bot,
            UUID(run.run),
        )
        await self.database.execute(
            "UPDATE threads SET origin='initiative' WHERE id=$1", UUID(run.thread)
        )
        await self.database.execute(
            "UPDATE runs SET trigger='initiative' WHERE id=$1", UUID(run.run)
        )

    async def delegating_run(self, text: str, child_reply: str) -> tuple[Run, str]:
        self.child_reply = child_reply
        child = uuid4()
        await self.database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='delegate'
               ON CONFLICT (space_id,bot_id,tool_id) DO UPDATE SET effect='allow'""",
            self.bot,
        )
        await self.database.execute(
            """INSERT INTO bots(id,parent_bot_id,space_id,name,handle,description_for_bots,
                 instructions,model_connection_id,model,sandbox_policy,status,depth,
                 created_by_user_id,accepts_bot_requests)
               SELECT $1,id,space_id,'Helper','helper','','',model_connection_id,$3,'none',
                 'active',1,created_by_user_id,true FROM bots WHERE id=$2""",
            child,
            self.bot,
            _CHILD_MODEL,
        )
        await self.database.execute(
            """INSERT INTO bot_ancestors(space_id,ancestor_bot_id,descendant_bot_id,distance)
               VALUES ($1,$2,$2,0),($1,$3,$2,1)""",
            self.space,
            child,
            self.bot,
        )
        return await self.new_run(text, ()), str(child)

    async def spend_delegations(self) -> None:
        await self.database.execute(
            """UPDATE bots SET run_limits=coalesce(run_limits,'{}'::jsonb)
                 ||'{"max_delegations":0}'::jsonb WHERE id=$1""",
            self.bot,
        )

    # What the run left

    def _part(self, part: dict[str, Any]) -> str:
        kind = part.get("type")
        if kind == "text":
            return str(part["text"])
        if kind == "reasoning":
            return f"reasoning {part['text']}"
        if kind == "tool_call":
            return f"call {part['call_id']} {self.script_name(part['tool_name'])}"
        if kind == "tool_result":
            return f"result {part['call_id']} {json.dumps(part['result'], separators=(',', ':'))}"
        return str(kind)

    async def read_messages(self, run: Run) -> list[str]:
        rows = await self.database.fetch(
            """SELECT role,parts::text AS parts FROM messages WHERE thread_id=$1
               AND position IS NOT NULL ORDER BY position""",
            UUID(run.thread),
        )
        return [
            f"{row['role']}: {' | '.join(self._part(p) for p in json.loads(row['parts']))}"
            for row in rows
        ]

    async def read_tool_calls(self, run: Run) -> list[ToolCallRow]:
        rows = await self.database.fetch(
            """SELECT status,is_error,cleared_at,decided_by_user_id,arguments::text AS arguments
               FROM tool_calls WHERE run_id=$1 ORDER BY id""",
            UUID(run.run),
        )
        return [
            ToolCallRow(
                row["status"],
                row["is_error"],
                row["cleared_at"] is not None,
                row["decided_by_user_id"] is not None,
                row["arguments"],
            )
            for row in rows
        ]

    async def read_children(self, run: Run) -> list[ChildRow]:
        rows = await self.database.fetch(
            """SELECT r.parent_run_id,tc.model_call_id,r.bot_id,r.status,
                 (SELECT parts->0->>'text' FROM messages WHERE thread_id=r.thread_id
                  ORDER BY position LIMIT 1) AS task
               FROM runs r JOIN tool_calls tc ON tc.id=r.parent_tool_call_id
               WHERE r.parent_run_id=$1 ORDER BY r.id""",
            UUID(run.run),
        )
        return [
            ChildRow(
                str(row["parent_run_id"]),
                row["model_call_id"],
                str(row["bot_id"]),
                row["task"],
                row["status"],
            )
            for row in rows
        ]


@asynccontextmanager
async def _worker(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Worker]:
    rig: list[_Worker] = []

    async def answer(request: web.Request) -> web.StreamResponse:
        return await rig[0].answer(request)

    async def models(_: web.Request) -> web.Response:
        return web.json_response({"data": [{"id": _MODEL}, {"id": _CHILD_MODEL}]})

    async def tools(request: web.Request) -> web.Response:
        return await rig[0].serve_tools(request)

    provider = web.Application()
    provider.router.add_get("/v1/models", models)
    provider.router.add_post("/v1/chat/completions", answer)
    tool_server = web.Application()
    tool_server.router.add_post("/", tools)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    prefix = f"/api/spaces/{space}"
    async with (
        TestServer(provider, host="127.0.0.1") as remote,
        TestServer(tool_server, host="127.0.0.1") as served,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, vault=vault)),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", user)},
        ) as client,
    ):
        created = await client.post(
            prefix + "/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Loopback",
                "baseUrl": str(remote.make_url("/v1")),
                "apiKey": secrets.token_urlsafe(32),
            },
        )
        assert created.status_code == 201, created.text
        connection = UUID(created.json()["id"])
        await client.post(f"{prefix}/model-connections/{connection}/models/refresh")
        bot = await client.post(
            prefix + "/bots",
            json={
                "name": "Sample",
                "instructions": "Be clear.",
                "modelConnectionId": str(connection),
                "model": _MODEL,
            },
        )
        assert bot.status_code == 201, bot.text
        server = uuid4()
        await database.execute(
            """INSERT INTO tool_connections(id,space_id,name,slug,url,transport,auth_kind,
                 credential_scope,trust,status,protocol_mode)
               VALUES($1,$2,'Sample kit',$3,$4,'streamable_http','none','space','trusted',
                 'ready','automatic')""",
            server,
            space,
            _SLUG,
            str(served.make_url("/")),
        )
        rig.append(
            _Worker(
                database, app_pool, client, vault, space, UUID(bot.json()["id"]), connection, server
            )
        )
        monkeypatch.setattr("drover.worker.remote.fetch", rig[0].read)
        yield rig[0]


@pytest.mark.parametrize("check", list(CHECKS))
async def test_the_worker_passes_the_run_runtime_suite(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    check: str,
) -> None:
    async with _worker(database, app_pool, monkeypatch) as rig:
        await CHECKS[check](rig)


def test_the_worker_is_asked_every_scenario_the_reference_holds() -> None:
    """ConformanceClaims: the worker claims every scenario of this suite, and each is a .NET one."""
    assert list(CHECKS) == list(REFERENCE)
