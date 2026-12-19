import asyncio
import secrets
from uuid import uuid4

import asyncpg
import httpx
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault


async def test_decisions(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    path = f"/api/spaces/{space}/decision-model"
    key = secrets.token_urlsafe(25)
    arrived, release = asyncio.Event(), asyncio.Event()
    provider = web.Application()

    async def reply(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer " + key
        asked = await request.json()
        assert asked["questions"]["q1"]["type"] == "noul"
        arrived.set()
        await release.wait()
        return web.json_response({"answers": {"q1": {"type": "noul", "noul": 0.95}}})

    provider.router.add_post("/decision", reply)
    async with (
        TestServer(provider, host="127.0.0.1") as remote,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Authorization": "Bearer " + tickets.issue("access", user)},
        ) as client,
    ):
        state = (await client.get(path)).json()
        assert len(state["kinds"]) == 5 and state["connection"] is None
        body = {
            "kind": "systemone_compatible",
            "model": "local-test",
            "address": str(remote.make_url("/decision")),
        }
        assert (
            await client.put(path, json=body | {"address": "https://user:pass@example.test/"})
        ).status_code == 400
        created = await client.put(path, json=body | {"apiKey": key})
        assert created.json()["hasKey"] and key not in created.text
        assert (await client.put(path, json=body)).json()["hasKey"]
        release.set()
        result = await client.post(path + "/test")
        assert result.json()["succeeded"] and result.json()["connection"]["status"] == "ready"
        release.clear()
        arrived.clear()
        pending = asyncio.create_task(client.post(path + "/test"))
        try:
            await asyncio.wait_for(arrived.wait(), 3)
            new = await client.put(path + "/key", json={"apiKey": secrets.token_urlsafe(24)})
            assert new.json()["status"] == "pending"
        finally:
            release.set()
        assert (await pending).status_code == 404
        changed = await client.put(path, json=body | {"address": "https://different.example.test/"})
        assert not changed.json()["hasKey"]
        assert (
            await database.fetchval("SELECT count(*) FROM secrets WHERE kind='decision_key'") == 0
        )
        assert (await client.delete(path)).status_code == 204
        assert (await client.delete(path)).status_code == 404
