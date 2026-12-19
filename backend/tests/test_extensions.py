import hashlib
import json
import secrets
from uuid import UUID, uuid4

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


async def test_extensions(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    space = await database.fetchval("SELECT id FROM spaces")
    path = f"/api/spaces/{space}/extensions"
    key = secrets.token_urlsafe(28)
    calls = []
    provider = web.Application()

    async def reply(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer " + key
        body = await request.json()
        calls.append(body["method"])
        if "id" not in body:
            return web.Response(status=202)
        result = (
            {"tools": []}
            if body["method"] == "tools/list"
            else {
                "protocolVersion": body["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "Demo", "version": "1"},
            }
        )
        return web.json_response({"jsonrpc": "2.0", "id": body["id"], "result": result})

    provider.router.add_post("/tools", reply)
    async with (
        TestServer(provider, host="127.0.0.1") as remote,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Authorization": "Bearer " + tickets.issue("access", user)},
        ) as client,
    ):
        recipe = {
            "kind": "mcp_connection",
            "name": "Demo",
            "url": str(remote.make_url("/tools")),
            "auth": "header",
            "headerName": "Authorization",
            "headerTemplate": "Bearer {key}",
        }
        package = {
            "version": 2,
            "name": "Demo",
            "id": "demo.package",
            "contents": [recipe],
            "settings": [{"key": "key", "label": "Key", "type": "secret"}],
        }
        invalid = package | {"contents": [recipe | {"url": "https://example.test/{key}"}]}
        assert (
            await client.post(path + "/preview", json={"package": json.dumps(invalid)})
        ).status_code == 400
        body = {"package": json.dumps(package)}
        preview = await client.post(path + "/preview", json=body)
        assert preview.json()["connection"]["isLocal"]
        result = await client.post(path, json=body)
        assert result.status_code == 201
        uri = result.headers["location"]
        assert (await client.post(path, json=body)).status_code == 400
        settings = {"settings": {"key": key}}
        assert (await client.post(uri + "/connection", json=settings)).status_code == 400
        assert not calls
        linked = await client.post(
            uri + "/connection", json=settings | {"acceptLocalAddress": True}
        )
        assert linked.status_code == 200
        assert calls and "tools/list" in calls
        assert linked.json()["filledSettings"] == {} and key not in linked.text
        assert key not in (await client.get(path)).text
        assert await database.fetchval("SELECT count(*) FROM secrets WHERE kind='tool_header'") == 1
        assert (await client.delete(uri)).status_code == 204
        assert (await client.get(f"/api/spaces/{space}/themes")).json() == []
        assert not (await client.get(path)).json()
        assert await database.fetchval("SELECT count(*) FROM secrets WHERE kind='tool_header'") == 0
        installed = uri.rsplit("/", 1)[-1]
        kept = {
            "package_id": "demo.package",
            "name": "Demo",
            "content_hash": hashlib.sha256(body["package"].encode()).hexdigest(),
        }
        log = [
            (row["action"], row["actor_id"], str(row["target_id"]), json.loads(row["data"]))
            for row in await database.fetch(
                """SELECT action,actor_id,target_id,data::text data FROM audit_log
                   WHERE target_kind='extension' ORDER BY ctid"""
            )
        ]
        connection = log[1][3]["changes"]["tool_connection_id"]["after"]
        assert log == [
            (
                "extension.imported",
                user.user_id,
                installed,
                {"changes": {name: {"before": None, "after": kept[name]} for name in kept}},
            ),
            (
                "extension.connected",
                user.user_id,
                installed,
                {"changes": {"tool_connection_id": {"before": None, "after": connection}}},
            ),
            (
                "extension.removed",
                user.user_id,
                installed,
                {"changes": {name: {"before": kept[name], "after": None} for name in kept}},
            ),
        ]
        assert UUID(connection) and key not in json.dumps(log, default=str)
        unlinked = await client.post(path, json=body)
        assert (await client.delete(unlinked.headers["location"])).status_code == 204
        assert (
            await database.fetchval(
                "SELECT count(*) FROM audit_log WHERE action='extension.removed'"
            )
            == 2
        )
