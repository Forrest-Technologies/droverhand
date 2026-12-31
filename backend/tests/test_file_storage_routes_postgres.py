from __future__ import annotations

import asyncio
import base64
import secrets
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files.remote import RemoteConfig
from drover.vault import Vault


async def test_storage_settings_are_admin_only_and_credentials_are_write_only(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("Files__Root", str(tmp_path))
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    url = f"/api/spaces/{space}/file-storage"
    local = {"kind": "local"}
    access = secrets.token_hex(16)
    secret = base64.b64encode(secrets.token_bytes(32)).decode()
    s3 = {
        "kind": "s3",
        "bucket": "space-files",
        "region": "us-east-1",
        "accessKey": access,
        "secret": secret,
    }
    azure = {"kind": "azure", "account": "spacefiles", "container": "documents", "secret": secret}
    endpoint = "https://files.example.test/dav"
    dav = {"kind": "webdav", "endpoint": endpoint, "username": "owner", "secret": secret}
    monkeypatch.setenv("DROVER_FILES_WEBDAV_BASE_URLS", endpoint)
    probes: list[str] = []
    unavailable = False

    class OfflineFiles:
        def __init__(self, config: RemoteConfig) -> None:
            assert config.secret == secret
            if config.kind == "s3":
                assert config.access_key == access
            probes.append(config.kind)

        async def put(self, key: str, path: Path) -> None:
            if unavailable:
                raise OSError(secret)
            self.data = await asyncio.to_thread(path.read_bytes)

        async def get(self, key: str, path: Path, limit: int) -> bool:
            await asyncio.to_thread(path.write_bytes, self.data)
            return True

        async def delete(self, key: str) -> None:
            pass

    monkeypatch.setattr("drover.files.destinations.RemoteFiles", OfflineFiles)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        client.headers["Authorization"] = "Bearer " + tickets.issue("access", member)
        assert (await client.get(url)).status_code == 403
        assert (await client.put(url, json=s3)).status_code == 403
        assert (await client.post(url + "/test", json=s3)).status_code == 403
        await database.execute(
            "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
            member.user_id,
            space,
        )
        assert (await client.get(url)).json()["kind"] == "local"
        assert (await client.get(f"/api/spaces/{uuid4()}/file-storage")).status_code == 404
        for invalid in (
            {},
            dict(local, secret=secret),
            dict(s3, accessKey=" "),
            dict(s3, endpoint=endpoint),
            dict(s3, region=1),
            dict(azure, secret=""),
            dict(dav, username=" "),
            dict(dav, bucket="extra"),
            dict(s3, bucket="!"),
            *({k: v for k, v in body.items() if k != "secret"} for body in (s3, azure, dav)),
        ):
            for method, path in (("PUT", url), ("POST", url + "/test")):
                response = await client.request(method, path, json=invalid)
                assert response.status_code == 400
                assert secret not in response.text and access not in response.text
        assert not probes
        for body in (s3, azure, dav):
            probe = await client.post(url + "/test", json=body)
            assert probe.status_code == 204 and not probe.content
        assert probes == ["s3", "azure", "webdav"]
        assert (await client.get(url)).json()["kind"] == "local"
        selected = await client.put(url, json=s3)
        assert selected.status_code == 200
        client.headers["Authorization"] = "Bearer " + tickets.issue("access", owner)
        saved = await client.get(url)
        assert (
            saved.json()
            == selected.json()
            == {
                "kind": "s3",
                "bucket": "space-files",
                "region": "us-east-1",
                "account": "",
                "container": "",
                "endpoint": "",
                "username": "",
            }
        )
        unavailable = True
        for method, path in (("PUT", url), ("POST", url + "/test")):
            response = await client.request(method, path, json=azure)
            assert response.status_code == 503
            assert secret not in response.text
        assert (await client.get(url)).json() == saved.json()
        assert (await client.post(url + "/test", json=local)).status_code == 204
        assert (await client.put(url, json=local)).json()["kind"] == "local"
        assert (await client.get(url)).json()["kind"] == "local"
