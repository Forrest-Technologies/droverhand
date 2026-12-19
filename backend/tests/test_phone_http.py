"""Phone credential lifecycle with a synthetic adapter and real tenant scopes."""

from __future__ import annotations

import asyncio
import secrets
from unittest.mock import AsyncMock, patch

import asyncpg
from cryptography.fernet import Fernet
from test_files_postgres import _client, _seed

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault
from drover.voice.protocols import PhoneTest
from drover.voice.providers import BlandPhoneProvider


async def test_private_phone_connection_lifecycle(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    owner, member, space, _ = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    path = f"/api/spaces/{space}/phone-connections/"
    url = path + "bland"
    first, second = secrets.token_urlsafe(20), secrets.token_urlsafe(20)
    body = {"kind": "bland", "apiKey": first}
    async with (
        await _client(app, tickets, owner) as admin,
        await _client(app, tickets, member) as other,
    ):
        listing = await other.get(path)
        assert listing.status_code == 200 and listing.json()["connections"] == []
        assert (await other.post(path, json=body)).status_code == 403
        results = await asyncio.gather(*(admin.post(path, json=body) for _ in range(2)))
        assert sorted(r.status_code for r in results) == [200, 409]
        assert all(first not in r.text for r in results)
        changed = await admin.post(url + "/key", json={"apiKey": second})
        assert changed.status_code == 200 and changed.json()["hasKey"]
        assert second not in changed.text
        with patch.object(
            BlandPhoneProvider,
            "test",
            new_callable=AsyncMock,
            return_value=PhoneTest(True, None, "Ready"),
        ) as probe:
            assert (await other.post(url + "/test")).status_code == 403
            checked = await admin.post(url + "/test")
            probe.assert_awaited_once_with(second)
        assert checked.status_code == 200 and checked.json()["connection"]["status"] == "ready"
        assert second not in (await other.get(path)).text
        assert (await other.delete(url)).status_code == 403
        assert (await admin.delete(url)).status_code == 204
        assert (await admin.delete(url)).status_code == 404
        assert (await admin.get(path)).json()["connections"] == []
