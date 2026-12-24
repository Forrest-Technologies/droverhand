"""What one input on a live sandbox screen costs, and that a revoked person still loses control."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import aiohttp
import asyncpg
import pytest
from cryptography.fernet import Fernet
from isolation_harness import server_dsn
from test_sandbox_live_screen_postgres import _app, _bytes, _serve, _text
from test_sandboxes_postgres import SyntheticProvider, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.sandboxes import screen_routes
from drover.sandboxes.runtime import SandboxRuntime
from drover.sandboxes.screen_hub import HUBS
from drover.vault import Vault

_CLICK = json.dumps({"type": "input", "kind": "click", "x": 2, "y": 3})
_GONE = {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING}


@pytest.fixture(autouse=True)
async def _reset_hubs() -> AsyncIterator[None]:
    HUBS.reset()
    yield
    HUBS.reset()


@dataclass
class _Screen:
    socket: aiohttp.ClientWebSocketResponse
    provider: SyntheticProvider
    owner: Identity
    space: UUID
    sent: list[str]

    async def click(self) -> dict[str, Any]:
        await self.socket.send_str(_CLICK)
        while True:
            answer = await _text(self.socket)
            if answer["type"] in {"ok", "error"}:
                return answer


@asynccontextmanager
async def _controlled_screen(database: asyncpg.Connection[Any]) -> AsyncIterator[_Screen]:
    """An owner's socket with control of the screen, on a pool that logs every statement."""
    dsn = server_dsn(str(await database.fetchval("SELECT current_database()")))
    role = f"{'&' if '?' in dsn else '?'}role=drover_app"
    # One connection, so that one log sees every statement.
    pool = await DatabasePool.open(dsn + role, max_size=1)
    try:
        owner, _, space, bot = await _seed(database, pool)
        vault = Vault([os.urandom(32)])
        provider = SyntheticProvider()
        await SandboxRuntime(pool, vault, provider, DEFAULT, space, owner.user_id).run(bot, "true")
        sent: list[str] = []
        async with pool.acquire() as connection:
            connection.add_query_logger(lambda entry: sent.append(entry.query))
        tickets = Tickets([Fernet.generate_key()])
        server, serving, port = await _serve(_app(pool, tickets, vault, provider))
        origin = f"http://127.0.0.1:{port}"
        path = f"{origin}/api/spaces/{space}/bots/{bot}/sandbox/screen/stream"
        headers = {"Origin": origin, "Authorization": "Bearer " + tickets.issue("access", owner)}
        try:
            async with (
                asyncio.timeout(60),
                aiohttp.ClientSession() as http,
                http.ws_connect(path, headers=headers) as socket,
            ):
                assert await _text(socket) == {"type": "ready", "control": False}
                # The hub marks the sandbox kept before it sends its first frame.
                await _bytes(socket)
                await socket.send_str(json.dumps({"type": "control", "on": True}))
                assert await _text(socket, "control") == {"type": "control", "on": True}
                yield _Screen(socket, provider, owner, space, sent)
        finally:
            server.should_exit = server.force_exit = True
            await serving
    finally:
        await pool.close()


def _starting(sent: list[str], words: str) -> int:
    return sum(statement.lstrip().startswith(words) for statement in sent)


async def test_an_input_makes_one_hold_check_and_six_transactions(
    database: asyncpg.Connection[Any],
) -> None:
    async with _controlled_screen(database) as screen:
        assert await screen.click() == {"type": "ok"}
        screen.sent.clear()
        assert await screen.click() == {"type": "ok"}
        sent = screen.sent
        shown = "\n---\n".join(sent)
        # Read under the sandbox's gate, and nowhere else on the way there.
        assert _starting(sent, "SELECT viewer_id FROM sandbox_screen_controls") == 1, shown
        assert _starting(sent, "SELECT true FROM sandbox_screen_controls") == 0, shown
        assert _starting(sent, "UPDATE sandbox_screen_controls") == 0, shown
        assert _starting(sent, "BEGIN;") == 6, shown


async def test_typing_renews_control_once_it_is_due(
    database: asyncpg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(screen_routes, "_RENEW_SECONDS", 0.0, raising=False)
    async with _controlled_screen(database) as screen:
        before = await database.fetchval("SELECT expires_at FROM sandbox_screen_controls")
        screen.sent.clear()
        assert await screen.click() == {"type": "ok"}
        assert _starting(screen.sent, "UPDATE sandbox_screen_controls") == 1
        assert await database.fetchval("SELECT expires_at FROM sandbox_screen_controls") > before


async def test_control_taken_by_another_viewer_refuses_the_next_input(
    database: asyncpg.Connection[Any],
) -> None:
    async with _controlled_screen(database) as screen:
        await database.execute("UPDATE sandbox_screen_controls SET viewer_id=gen_random_uuid()")
        answer = await screen.click()
        assert answer["type"] == "error" and "Take control" in answer["text"]
        assert screen.provider.inputs == []


async def test_a_person_who_loses_the_role_is_refused_at_their_next_input(
    database: asyncpg.Connection[Any],
) -> None:
    async with _controlled_screen(database) as screen:
        assert await screen.click() == {"type": "ok"}
        await database.execute(
            "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
            screen.owner.user_id,
            screen.space,
        )
        answer = await screen.click()
        assert answer["type"] == "error" and "Owners and admins" in answer["text"]
        assert len(screen.provider.inputs) == 1


async def test_messages_do_not_put_off_the_access_check(
    database: asyncpg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The route's clock runs ahead by what the test adds, so most of the interval passes at once.
    ahead = [0.0]
    monkeypatch.setattr(
        screen_routes,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + ahead[0]),
    )
    monkeypatch.setattr(screen_routes, "_CHECK_SECONDS", 60.0)
    async with _controlled_screen(database) as screen:
        await database.execute(
            "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
            screen.owner.user_id,
            screen.space,
        )
        ahead[0] = 59.0
        await screen.socket.send_str(json.dumps({"type": "stay"}))
        # A second is left of the interval. A wait started afresh by the message takes sixty.
        async with asyncio.timeout(30):
            while (await screen.socket.receive()).type not in _GONE:
                pass
        assert await database.fetchval("SELECT count(*) FROM sandbox_screen_controls") == 0
