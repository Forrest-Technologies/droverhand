"""The memory service per bot (#1054): the switch, and whether the service answers."""

from __future__ import annotations

import os
import secrets
import sys
from datetime import timedelta
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_image_tool import _seed
from test_memory_feed import Recording, _feed

from drover import __main__ as entry
from drover.accounts.credentials import Identity
from drover.bots import bot_routes
from drover.data import DatabasePool
from drover.memory.provider import MemoryLimits, MemoryRefused
from drover.memory.registry import load_memory, service_name
from drover.policy import DEFAULT, Policy
from drover.worker.feed import MemoryFeed
from drover.worker.ledger import Claim

_OFF = (
    """UPDATE bots SET memory_settings='{"enabled":true,"use_memory_service":false}' WHERE id=$1"""
)


async def _finished(database: asyncpg.Connection) -> Claim:
    """A completed run whose reply the service would be sent."""
    claim, _, reply, _ = await _seed(database)
    await database.execute(
        """UPDATE messages SET parts='[{"type":"text","text":"Noted."}]' WHERE id=$1""", reply
    )
    return claim


async def _run(database: asyncpg.Connection, feed: MemoryFeed, claim: Claim) -> str | None:
    """One run's calls to the service: a recall before it, and its words after it."""
    claim.calls.memory_working = None
    await database.execute("UPDATE runs SET status='running' WHERE id=$1", claim.run)
    _, reason = await feed.recall_or_reason(claim)
    await database.execute("UPDATE runs SET status='completed' WHERE id=$1", claim.run)
    await feed.remember(claim)
    return reason


async def _failed_at(database: asyncpg.Connection) -> object:
    return await database.fetchval("SELECT failed_at FROM memory_service_status")


def _client(pool: DatabasePool, claim: Claim, policy: Policy = DEFAULT) -> httpx.AsyncClient:
    app = FastAPI()
    owner = Identity(claim.user, uuid4(), "owner-stamp")
    app.include_router(bot_routes(FixedAuthentication(owner, pool), pool, policy))
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"https://test/api/spaces/{claim.space}/bots/{claim.bot}",
    )


async def test_a_bot_with_the_service_switched_off_sends_and_recalls_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _finished(database)
    async with _feed(database, app_pool, claim.bot) as (feed, provider):
        await _run(database, feed, claim)
        assert provider.requests
        provider.requests.clear()
        await database.execute(_OFF, claim.bot)
        assert await _run(database, feed, claim) is None
        assert not provider.requests


async def test_the_status_is_written_when_the_service_stops_and_starts_answering_only(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = await _finished(database)
    written: list[bool] = []
    store = MemoryFeed._store_status

    async def counted(self: MemoryFeed, c: Claim, *, working: bool) -> None:
        written.append(working)
        await store(self, c, working=working)

    monkeypatch.setattr(MemoryFeed, "_store_status", counted)

    async def fails(provider: Recording) -> str | None:
        # Two calls: the recall and the first of the words sent after the run.
        provider.failures.extend([MemoryRefused(429), MemoryRefused(429)])
        return await _run(database, feed, claim)

    async with _feed(database, app_pool, claim.bot) as (feed, provider):
        await _run(database, feed, claim)
        assert written == [] and await _failed_at(database) is None

        assert await fails(provider) == "retry_later"
        first = await _failed_at(database)
        assert written == [False] and first is not None
        await fails(provider)
        assert written == [False] and await _failed_at(database) == first

        # A failure that goes on is told again before it is an hour old.
        await database.execute(
            "UPDATE memory_service_status SET failed_at=now()-interval '6 minutes'"
        )
        old = await _failed_at(database)
        await fails(provider)
        assert written == [False, False] and await _failed_at(database) != old

        await _run(database, feed, claim)
        assert written == [False, False, True] and await _failed_at(database) is None
        await _run(database, feed, claim)
        assert len(written) == 3


async def test_the_last_call_of_a_run_decides_whether_the_service_works(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _finished(database)
    async with _feed(database, app_pool, claim.bot) as (feed, provider):
        # The recall fails and the words sent after the run are taken.
        provider.failures.append(MemoryRefused(500))
        assert await _run(database, feed, claim) == "unreachable"
        assert await _failed_at(database) is None

        # A run with nothing to send still says that its recall failed.
        feed._resting = (0.0, "")
        await database.execute("UPDATE runs SET tainted=true WHERE id=$1", claim.run)
        provider.failures.append(MemoryRefused(401))
        assert await _run(database, feed, claim) == "invalid_key"
        assert await _failed_at(database) is not None


async def test_the_bot_editor_is_told_the_service_and_whether_it_answers(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim, _, _, _ = await _seed(database)

    async def status(policy: Policy = DEFAULT) -> object:
        async with _client(app_pool, claim, policy) as client:
            reply = await client.get("/definition")
        assert reply.status_code == 200
        return reply.json()["memoryService"]

    monkeypatch.delenv("Drover__Memory__Provider", raising=False)
    assert await status() is None
    monkeypatch.setenv("Drover__Memory__Provider", "honcho")
    quiet = {"waiting": False, "leadRecalls": False}
    assert await status() == {"name": "Honcho", "working": True} | quiet
    assert await status(Policy.resolve(overrides={"AllowMemoryService": "false"})) is None

    for ago, working in ((timedelta(minutes=59), False), (timedelta(minutes=61), True)):
        await database.execute(
            """INSERT INTO memory_service_status(space_id,failed_at) VALUES($1,now()-$2::interval)
               ON CONFLICT(space_id) DO UPDATE SET failed_at=excluded.failed_at""",
            claim.space,
            ago,
        )
        assert await status() == {"name": "Honcho", "working": working} | quiet


async def test_the_switch_is_on_until_it_is_turned_off_and_an_older_client_leaves_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim, _, _, _ = await _seed(database)
    settings = {
        "enabled": True,
        "compaction": "summarization",
        "compactAtTokens": None,
        "keepRecentMessages": None,
    }

    async with _client(app_pool, claim) as client:

        async def saved(**changes: object) -> object:
            reply = await client.put("/definition", json={"memorySettings": settings | changes})
            assert reply.status_code == 200
            return reply.json()["memorySettings"]["useMemoryService"]

        assert (await client.get("/definition")).json()["memorySettings"]["useMemoryService"]
        assert await saved() is True
        assert await saved(useMemoryService=False) is False
        assert await saved(enabled=False) is False
        assert await saved(useMemoryService=True) is True


def test_a_server_without_a_memory_service_names_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("Drover__Memory__Provider", " ")
    assert service_name(DEFAULT) is None
    monkeypatch.setenv("Drover__Memory__Provider", "Honcho")
    assert service_name(DEFAULT) == "Honcho"


async def test_the_setting_chooses_the_service_and_an_empty_one_means_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("Drover__Memory__Provider", "")
    assert load_memory(DEFAULT) is None
    monkeypatch.setenv("Drover__Memory__Provider", " Honcho ")
    monkeypatch.setenv("Drover__Memory__Honcho__BaseUrl", "https://memory.example.invalid")
    monkeypatch.setenv("Drover__Memory__RememberTimeoutSeconds", "7")
    monkeypatch.setenv("Drover__Memory__RecallTimeoutSeconds", "3")
    monkeypatch.setenv("Drover__Memory__RecallMaxCharacters", "900")
    assert load_memory(Policy.resolve(overrides={"AllowMemoryService": "false"})) is None
    service = load_memory(DEFAULT)
    assert service is not None
    await service.aclose()
    assert (service.kind, service.name) == ("honcho", "Honcho")
    assert service.limits == MemoryLimits(7, 3, 900)
    monkeypatch.setenv("Drover__Memory__RecallTimeoutSeconds", "0")
    with pytest.raises(ValueError, match="Invalid memory service limits"):
        load_memory(DEFAULT)


@pytest.mark.parametrize("arguments", [[], ["--worker"]], ids=["api", "worker"])
def test_an_unknown_memory_service_stops_the_start_and_lists_the_known_ones(
    arguments: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    environment = {
        "Database__Host": "database.example.invalid",
        "Database__AppPassword": secrets.token_urlsafe(24),
        "Drover__Memory__Provider": "elsewhere",
    }
    monkeypatch.setattr(os, "environ", environment)
    monkeypatch.setattr(sys, "argv", ["drover", *arguments])
    assert entry.main() == 1
    said = capsys.readouterr().err
    assert (
        "Drover__Memory__Provider names a memory service this server does not know. "
        "Set it to one of: honcho, mem0. Leave it empty for no memory service.\n"
    ) in said
    assert "elsewhere" not in said
