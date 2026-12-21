"""Live sandbox screen: permission, no wake, exclusive control, recovery. Synthetic provider."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from typing import Any

import aiohttp
import asyncpg
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from test_sandbox_takeover_postgres import _waiting_handover
from test_sandboxes_postgres import SyntheticProvider, _seed

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.sandboxes.screen_control import take
from drover.sandboxes.screen_routes import screen_routes
from drover.vault import Vault


def _app(
    pool: DatabasePool, tickets: Tickets, vault: Vault, provider: SyntheticProvider
) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    router = screen_routes(Authentication(Accounts(pool), tickets), pool, vault, provider, DEFAULT)
    app.include_router(router, prefix="/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/sandbox")
    return app


async def _serve(app: FastAPI) -> tuple[uvicorn.Server, asyncio.Task[None], int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    return server, serving, port


async def test_watching_a_paused_sandbox_does_not_resume_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    await runtime.pause(bot)
    with pytest.raises(SandboxRefusal, match="paused"):
        await runtime.watch_open(bot)
    assert provider.paused
    row = await database.fetchrow("SELECT state FROM sandboxes WHERE owner_bot_id=$1", bot)
    assert row is not None and row["state"] == "paused"


async def test_exclusive_control_blocks_another_person_and_a_bot_then_releases(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    owner_runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await owner_runtime.run(bot, "true")
    sandbox, _ = await owner_runtime.watch_open(bot)
    await take(app_pool, space, owner.user_id, sandbox, owner.session_id)

    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        member.user_id,
        space,
    )
    other = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, member.user_id)
    with pytest.raises(SandboxRefusal, match="control"):
        await other.input(bot, _click(), operator=True, session=member.session_id)

    bot_runtime = SandboxRuntime(
        app_pool, vault, provider, DEFAULT, space, owner.user_id, of_a_run=True
    )
    with pytest.raises(SandboxRefusal, match="control"):
        await bot_runtime.screen(bot, wake=False)

    await owner_runtime.input(bot, _click(), operator=True, session=owner.session_id)
    assert provider.inputs[-1]["kind"] == "click"

    from drover.sandboxes.screen_control import release

    await release(app_pool, space, owner.user_id, sandbox, owner.session_id)
    await other.input(bot, _click(), operator=True, session=member.session_id)


async def test_a_run_hold_still_blocks_bots_and_keeps_the_asked_person(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    await _waiting_handover(database, owner, space, bot)
    bot_runtime = SandboxRuntime(
        app_pool, vault, provider, DEFAULT, space, owner.user_id, of_a_run=True
    )
    with pytest.raises(SandboxRefusal, match="held"):
        await bot_runtime.screen(bot, wake=False)
    await runtime.watch_may_control(bot)
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        member.user_id,
        space,
    )
    other = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, member.user_id)
    with pytest.raises(SandboxRefusal, match="held"):
        await other.watch_may_control(bot)


async def test_the_stream_requires_an_owner_and_the_same_origin(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    try:
        async with asyncio.timeout(15), aiohttp.ClientSession() as http:
            await _refused(
                http, path, origin="https://evil.example", token=tickets.issue("access", owner)
            )
            await _refused(http, path, origin=origin, token=tickets.issue("access", member))
            async with http.ws_connect(
                path,
                headers={
                    "Origin": origin,
                    "Authorization": "Bearer " + tickets.issue("access", owner),
                },
            ) as first:
                ready = await _text(first)
                assert ready == {"type": "ready", "control": False}
                frame = await _bytes(first)
                assert frame[0] == 0x02
                await first.send_str(json.dumps({"type": "input", "kind": "click", "x": 2, "y": 3}))
                refused = await _text(first, "error")
                assert "control" in refused["text"].lower() or "Take control" in refused["text"]
                await first.send_str(json.dumps({"type": "control", "on": True}))
                granted = await _text(first, "control")
                assert granted == {"type": "control", "on": True}
            await asyncio.sleep(0.1)
            assert not await database.fetchval(
                "SELECT true FROM sandbox_screen_controls WHERE user_id=$1", owner.user_id
            )
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def _refused(http: aiohttp.ClientSession, path: str, *, origin: str, token: str) -> None:
    try:
        async with http.ws_connect(
            path, headers={"Origin": origin, "Authorization": "Bearer " + token}
        ) as socket:
            message = await socket.receive()
            assert message.type in {
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.CLOSING,
            }
    except aiohttp.WSServerHandshakeError:
        return


async def _text(socket: aiohttp.ClientWebSocketResponse, kind: str | None = None) -> dict[str, Any]:
    while True:
        message = await socket.receive()
        if message.type == aiohttp.WSMsgType.TEXT:
            body = json.loads(message.data)
            if not isinstance(body, dict):
                raise AssertionError("The screen message was not an object.")
            if kind is None or body.get("type") == kind:
                return body
        elif message.type != aiohttp.WSMsgType.BINARY:
            raise AssertionError(message.type)


async def _bytes(socket: aiohttp.ClientWebSocketResponse) -> bytes:
    while True:
        message = await socket.receive()
        if message.type == aiohttp.WSMsgType.BINARY:
            return bytes(message.data)
        if message.type != aiohttp.WSMsgType.TEXT:
            raise AssertionError(message.type)


def _click() -> Any:
    from drover.sandboxes.contracts import SandboxInput

    return SandboxInput(kind="click", x=2, y=3)


async def test_member_cannot_watch(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    await SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id).run(bot, "true")
    with pytest.raises(SandboxRefusal) as refused:
        await SandboxRuntime(app_pool, vault, provider, DEFAULT, space, member.user_id).watch_open(
            bot
        )
    assert refused.value.status == 403
    del owner
