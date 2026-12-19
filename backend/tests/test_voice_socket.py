"""A real server on a loopback port upgrades the live-call route to a WebSocket."""

from __future__ import annotations

import asyncio
import json
import socket

import aiohttp
import asyncpg
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from test_call_guard import Live
from test_files_postgres import _client, _seed

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.voice import calls


async def test_the_served_call_route_completes_a_websocket_upgrade_and_carries_frames(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
    live = Live()
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        calls.call_routes(Authentication(Accounts(app_pool), tickets), app_pool, live)
    )
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    # Listening already, so the first connection waits in the backlog until the server starts.
    listener.listen(8)
    port = listener.getsockname()[1]
    # The same defaults the server starts with: the WebSocket protocol is whichever one is installed.
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(15), aiohttp.ClientSession() as http:
            origin = f"http://127.0.0.1:{port}"
            async with http.ws_connect(
                f"{origin}/api/spaces/{space}/threads/{thread}/call",
                headers={
                    "Origin": origin,
                    "Cookie": "__Host-Drover.Session=" + tickets.issue("session", owner),
                },
            ) as call:
                assert call.protocol is None and not call.closed
                assert json.loads(await call.receive_str())["type"] == "ready"
                await call.send_bytes(b"sample")
                assert json.loads(await call.receive_str()) == {
                    "type": "person_said",
                    "text": "question",
                }
                assert json.loads(await call.receive_str())["type"] == "bot_said"
    finally:
        # The synthetic provider never reads again, so the open call is ended with the server.
        server.should_exit = server.force_exit = True
        await serving
