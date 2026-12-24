"""Project requests for a space that cannot exist."""

from __future__ import annotations

import secrets
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool


_PROJECT = f"projects/{UUID(int=1)}"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "projects", {"name": "Plan"}),
        ("PUT", _PROJECT, {"name": "Plan"}),
        ("DELETE", _PROJECT, None),
    ],
)
async def test_the_space_of_all_zeros_is_answered_as_unknown(
    database: asyncpg.Connection, app_pool: DatabasePool, method: str, path: str, body: object
) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@projects.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        for space in (UUID(int=0), uuid4()):
            answer = await client.request(method, f"/api/spaces/{space}/{path}", json=body)
            assert answer.status_code == 404
