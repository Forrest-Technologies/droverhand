"""Live sandbox screen: permission, no wake, exclusive control, recovery. Synthetic provider."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import aiohttp
import asyncpg
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from test_sandbox_takeover_postgres import _waiting_handover
from test_sandboxes_postgres import SyntheticProvider, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.sandboxes.screen_control import release, take
from drover.sandboxes.screen_hub import HUBS
from drover.sandboxes.screen_routes import screen_routes
from drover.vault import Vault

_SESSION = "__Host-Drover.Session"


@pytest.fixture(autouse=True)
async def _reset_hubs() -> AsyncIterator[None]:
    HUBS.reset()
    yield
    HUBS.reset()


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
    viewer = uuid4()
    await take(app_pool, space, owner.user_id, sandbox, owner.session_id, viewer)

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

    with pytest.raises(SandboxRefusal, match="control"):
        await owner_runtime.input(bot, _click(), operator=True, session=owner.session_id)

    await owner_runtime.input(bot, _click(), operator=True, session=owner.session_id, viewer=viewer)
    assert provider.inputs[-1]["kind"] == "click"

    await release(app_pool, space, owner.user_id, sandbox, viewer)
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
            await _refused(
                http,
                path,
                origin="https://evil.example",
                cookie=tickets.issue("session", owner),
            )
            async with http.ws_connect(
                path,
                headers={
                    "Origin": origin,
                    "Cookie": f"{_SESSION}={tickets.issue('session', owner)}",
                },
            ) as cookie_socket:
                ready = await _text(cookie_socket)
                assert ready == {"type": "ready", "control": False}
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
            await _control_released(database, owner)
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def test_two_tabs_of_the_same_login_do_not_share_or_release_control(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    headers = {
        "Origin": origin,
        "Authorization": "Bearer " + tickets.issue("access", owner),
    }
    try:
        async with asyncio.timeout(20), aiohttp.ClientSession() as http:
            async with http.ws_connect(path, headers=headers) as first:
                assert await _text(first) == {"type": "ready", "control": False}
                await first.send_str(json.dumps({"type": "control", "on": True}))
                assert await _text(first, "control") == {"type": "control", "on": True}
                holder = await database.fetchval(
                    "SELECT viewer_id FROM sandbox_screen_controls WHERE user_id=$1",
                    owner.user_id,
                )
                assert holder is not None
                async with http.ws_connect(path, headers=headers) as second:
                    assert await _text(second) == {"type": "ready", "control": False}
                    await second.send_str(json.dumps({"type": "control", "on": True}))
                    refused = await _text(second, "error")
                    assert "control" in refused["text"].lower()
                    await second.send_str(
                        json.dumps({"type": "input", "kind": "click", "x": 2, "y": 3})
                    )
                    blocked = await _text(second, "error")
                    assert "control" in blocked["text"].lower() or "Take control" in blocked["text"]
                await asyncio.sleep(0.1)
                still = await database.fetchval(
                    "SELECT viewer_id FROM sandbox_screen_controls WHERE user_id=$1",
                    owner.user_id,
                )
                assert still == holder
                await first.send_str(json.dumps({"type": "input", "kind": "click", "x": 4, "y": 5}))
                assert await _text(first, "ok") == {"type": "ok"}
            await _control_released(database, owner)
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def test_another_session_cannot_take_control_or_send_snapshot_input(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    sandbox, _ = await runtime.watch_open(bot)
    viewer = uuid4()
    await take(app_pool, space, owner.user_id, sandbox, owner.session_id, viewer)
    other = await _second_session(database, owner)
    with pytest.raises(SandboxRefusal, match="control"):
        await take(app_pool, space, owner.user_id, sandbox, other.session_id, uuid4())
    with pytest.raises(SandboxRefusal, match="control"):
        await runtime.input(bot, _click(), operator=True, session=other.session_id)
    await release(app_pool, space, owner.user_id, sandbox, viewer)


async def test_expired_control_cannot_accept_input(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    try:
        async with (
            asyncio.timeout(15),
            aiohttp.ClientSession() as http,
            http.ws_connect(
                path,
                headers={
                    "Origin": origin,
                    "Authorization": "Bearer " + tickets.issue("access", owner),
                },
            ) as first,
        ):
            assert await _text(first) == {"type": "ready", "control": False}
            await first.send_str(json.dumps({"type": "control", "on": True}))
            assert await _text(first, "control") == {"type": "control", "on": True}
            await database.execute(
                "UPDATE sandbox_screen_controls SET expires_at=now() - interval '1 second'"
            )
            await first.send_str(json.dumps({"type": "input", "kind": "click", "x": 2, "y": 3}))
            refused = await _text(first, "error")
            assert "Take control" in refused["text"] or "control" in refused["text"].lower()
            assert provider.inputs == []
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def test_a_failed_ready_send_detaches_the_viewer(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    sandbox, _ = await runtime.watch_open(bot)
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    try:
        async with asyncio.timeout(15), aiohttp.ClientSession() as http:
            socket_ = await http.ws_connect(
                path,
                headers={
                    "Origin": origin,
                    "Authorization": "Bearer " + tickets.issue("access", owner),
                },
            )
            await socket_.close()
            await asyncio.sleep(0.2)
            hub = HUBS.get(space, sandbox)
            assert hub is None or hub.viewers == 0
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def test_another_space_cannot_read_or_watch_the_screen(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    sandbox, _ = await runtime.watch_open(bot)
    await take(app_pool, space, owner.user_id, sandbox, owner.session_id, uuid4())
    stranger = await Accounts(app_pool).register(
        f"{uuid4()}@example.test", "Stranger", "stranger-password-1", None
    )
    other_space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", stranger.user_id
    )
    assert isinstance(other_space, UUID)
    async with TenantScope(
        app_pool.raw_pool, TenantContext(other_space, stranger.user_id)
    ).begin() as work:
        assert (
            await work.connection.fetchval(
                "SELECT true FROM sandbox_screen_controls WHERE sandbox_id=$1", sandbox
            )
            is None
        )
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert await work.connection.fetchval(
            "SELECT true FROM sandbox_screen_controls WHERE sandbox_id=$1", sandbox
        )
    tickets = Tickets([Fernet.generate_key()])
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    try:
        async with asyncio.timeout(15), aiohttp.ClientSession() as http:
            await _refused(http, path, origin=origin, token=tickets.issue("access", stranger))
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def _second_session(database: asyncpg.Connection[Any], identity: Identity) -> Identity:
    session = uuid4()
    await database.execute(
        "INSERT INTO user_sessions(id,user_id,created_at,last_seen_at) VALUES($1,$2,now(),now())",
        session,
        identity.user_id,
    )
    return Identity(identity.user_id, session, identity.stamp)


async def _control_released(database: asyncpg.Connection[Any], owner: Identity) -> None:
    """The server gives control back after the socket closes. The caller's timeout bounds this."""
    while True:
        held = await database.fetchval(
            "SELECT true FROM sandbox_screen_controls WHERE user_id=$1", owner.user_id
        )
        if not held:
            return
        await asyncio.sleep(0.02)


async def _refused(
    http: aiohttp.ClientSession,
    path: str,
    *,
    origin: str,
    token: str | None = None,
    cookie: str | None = None,
) -> None:
    headers = {"Origin": origin}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if cookie is not None:
        headers["Cookie"] = f"{_SESSION}={cookie}"
    try:
        async with http.ws_connect(path, headers=headers) as socket:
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


async def test_a_replaced_sandbox_handle_closes_the_viewer(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    server, serving, port = await _serve(_app(app_pool, tickets, vault, provider))
    origin = f"http://127.0.0.1:{port}"
    path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
    try:
        async with (
            asyncio.timeout(25),
            aiohttp.ClientSession() as http,
            http.ws_connect(
                path,
                headers={
                    "Origin": origin,
                    "Authorization": "Bearer " + tickets.issue("access", owner),
                },
            ) as first,
        ):
            assert await _text(first) == {"type": "ready", "control": False}
            await database.execute(
                """UPDATE sandboxes SET provider_sandbox_id='replaced-' || provider_sandbox_id
                   WHERE owner_bot_id=$1 AND state='running'""",
                bot,
            )
            closed = False
            deadline = asyncio.get_running_loop().time() + 20
            while asyncio.get_running_loop().time() < deadline:
                message = await asyncio.wait_for(first.receive(), timeout=20)
                if message.type in {
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSED,
                    aiohttp.WSMsgType.CLOSING,
                }:
                    closed = True
                    break
                if message.type == aiohttp.WSMsgType.TEXT:
                    body = json.loads(message.data)
                    if isinstance(body, dict) and body.get("type") == "notice":
                        text = str(body.get("text", "")).lower()
                        assert "replaced" in text or "paused" in text
            assert closed
    finally:
        server.should_exit = server.force_exit = True
        await serving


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
