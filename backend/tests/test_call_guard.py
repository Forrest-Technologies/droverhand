"""Real ASGI handshake, scoped transcript writes and mid-call revocation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

import asyncpg
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope
from test_files_postgres import _client, _seed
from test_voice_postgres import SyntheticRealtime

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.voice import calls
from drover.voice.protocols import LiveCallInput, LiveCallOutput


class Live(SyntheticRealtime):
    def __init__(self) -> None:
        super().__init__()
        self.closed = asyncio.Event()

    async def connect(
        self, space_id: UUID, user_id: UUID, thread_id: UUID, incoming: AsyncIterator[LiveCallInput]
    ) -> AsyncIterator[LiveCallOutput]:
        try:
            yield {"type": "ready", "model": "synthetic"}
            assert await anext(incoming) == b"sample"
            yield {"type": "person_said", "text": "question"}
            yield {"type": "bot_said", "text": "answer"}
            await asyncio.Event().wait()
        finally:
            self.closed.set()


async def test_call_rechecks_the_cookie_session_and_cancels_provider(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
    live = Live()
    accounts = Accounts(app_pool)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(calls.call_routes(Authentication(accounts, tickets), app_pool, live))
    path = f"/api/spaces/{space}/threads/{thread}/call"
    token = tickets.issue("session", owner)
    cookie = "__Host-Drover.Session=" + token
    async with await _client(app, tickets, owner) as client:
        blocked = await client.get(path, headers={"origin": "https://other.test"})
        assert blocked.status_code == 403
        ready = await client.get(path)
        assert (
            ready.status_code == 426 and ready.json()["title"] == "Open a live call as a WebSocket."
        )
    monkeypatch.setattr(calls, "_CHECK_SECONDS", 0.1)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)
        if "bot_said" in message.get("text", ""):
            await accounts.end(owner)

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    inputs.put_nowait({"type": "websocket.receive", "bytes": b"sample"})
    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "scheme": "wss",
        "headers": [
            (b"host", b"app.example.test"),
            (b"cookie", cookie.encode()),
            (b"origin", b"https://app.example.test:443"),
        ],
        "subprotocols": [],
    }
    async with asyncio.timeout(5):
        await app(scope, inputs.get, send)
    assert sent[0]["type"] == "websocket.accept"
    assert sent[-1]["type"] == "websocket.close" and sent[-1]["code"] == 1008
    assert live.closed.is_set()
    assert (
        await database.fetchval("SELECT count(*) FROM messages WHERE thread_id=$1", UUID(thread))
        == 2
    )
