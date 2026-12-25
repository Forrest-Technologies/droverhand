"""A bot proposes a tool server. The checks contact nothing."""

from __future__ import annotations

from typing import cast
from uuid import uuid4

import pytest

from drover.data import TenantWork
from drover.mcp.propose import refusal
from drover.policy import DEFAULT, Policy


class Connection:
    def __init__(self, role: str = "owner", existing: str | None = None) -> None:
        self.role = role
        self.existing = existing

    async def fetchval(self, sql: str, *_args: object) -> object:
        if "memberships" in sql:
            return self.role
        return self.existing


class Work:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection


async def test_propose_refuses_before_a_card_and_contacts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def boom(*_args: object, **_kwargs: object) -> None:
        calls["n"] += 1
        raise AssertionError("propose_connection must not open a network connection")

    monkeypatch.setattr("httpx.AsyncClient.request", boom)
    work = cast(TenantWork, Work(Connection()))
    space, user = uuid4(), uuid4()
    assert (
        await refusal(
            work, DEFAULT, space, user, {"url": "http://tools.example.test/mcp", "name": "Docs"}
        )
        == "Give the tool server an https address."
    )
    assert (
        await refusal(
            work,
            DEFAULT,
            space,
            user,
            {"url": "https://user:secret@tools.example.test/mcp", "name": "Docs"},
        )
        == "Give the address without its query. A key is added in Tools."
    )
    assert (
        await refusal(
            work,
            DEFAULT,
            space,
            user,
            {"url": "https://tools.example.test/mcp?key=1", "name": "Docs"},
        )
        == "Give the address without its query. A key is added in Tools."
    )
    member = cast(TenantWork, Work(Connection(role="member")))
    assert (
        await refusal(
            member,
            DEFAULT,
            space,
            user,
            {"url": "https://tools.example.test/mcp", "name": "Docs"},
        )
        == "Only an owner or admin can add a tool server. Ask one of them to add it in Tools."
    )
    taken = cast(TenantWork, Work(Connection(existing="Docs")))
    assert (
        await refusal(
            taken,
            DEFAULT,
            space,
            user,
            {"url": "https://tools.example.test/mcp", "name": "Docs"},
        )
        == "Docs is already connected."
    )
    hosted = Policy.resolve("hosted", {}, protected_keys=True, terms="1")
    assert (
        await refusal(
            work,
            hosted,
            space,
            user,
            {"url": "https://tools.example.test/mcp", "name": "Docs"},
        )
        == "This server does not allow adding tool servers."
    )
    assert (
        await refusal(
            work,
            DEFAULT,
            space,
            user,
            {"url": "https://tools.example.test/mcp", "name": "Docs"},
        )
        is None
    )
    assert calls["n"] == 0
