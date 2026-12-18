"""Standards vector and account/device privacy tests, with no push service traffic."""

import os
import secrets
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.push.channel import Channel, address, decode, encode, encrypt, subscription
from drover.vault import Vault

# Public RFC 8291 Appendix A test inputs.
PUBLIC = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


def test_rfc8291_encryption() -> None:
    key = ec.derive_private_key(
        int.from_bytes(decode("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1()
    )
    _, receiver, secret = subscription("https://push.example.test/device", PUBLIC, AUTH)
    msg = decode("V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24")
    result = encrypt(msg, receiver, secret, key, decode("DGv6ra1nlYgDCS1FRnbzlw"))
    assert (
        encode(result[86:])
        == "8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ"
    )


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1/",
        "http://example.test",
        "https://[::1]/",
        "https://foo@public.test",
        "https://169.254.169.254/",
    ],
)
def test_private_endpoint(value: str) -> None:
    with pytest.raises(ValueError):
        address(value)


async def test_registration(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    tickets = Tickets([Fernet.generate_key()])
    push = Channel(ec.generate_private_key(ec.SECP256R1()), "https://public.example.test")
    app = create_app(app_pool, tickets, push=push)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"Authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        path = "/api/push/device"
        assert (await client.get("/api/push/key")).json()["publicKey"] == push.public
        old = "https://notify.example.test/device"
        new = old + "/next"
        body = {"endpoint": old, "publicKey": PUBLIC, "authSecret": AUTH}
        assert (await client.put(path, json=body | {"publicKey": "bad"})).status_code == 400
        assert (await client.put(path, json=body)).status_code == 204
        with patch.object(Channel, "send", new_callable=AsyncMock, return_value=204) as send:
            assert (await client.post(path + "/test", json={"endpoint": new})).status_code == 404
            assert (await client.post(path + "/test", json={"endpoint": old})).status_code == 204
            send.assert_awaited_once_with(
                old, PUBLIC, AUTH, user.user_id, "device.test", UUID(int=0)
            )
        move = {"previousEndpoint": old, "device": body | {"endpoint": new}}
        assert (await client.post(path + "/move", json=move)).status_code == 204
        assert (await client.post(path + "/move", json=move)).status_code == 404
        for endpoint in [old, new]:
            state = await client.post(path + "/state", json={"endpoint": endpoint})
            assert state.json() == {"on": endpoint == new, "accountId": str(user.user_id)}
        cid, bot = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
          VALUES ($1,$2,'Model','openai_compatible','none','space','ready')""",
            cid,
            space,
        )
        await database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
           model,sandbox_policy,status,depth,created_by_user_id) VALUES ($1,$2,'Test','test','','',$3,'example','none','active',0,$4)""",
            bot,
            space,
            cid,
            user.user_id,
        )
        prefix = f"/api/spaces/{space}/bots/{bot}"
        thread = (await client.put(prefix + "/main-thread")).json()["id"]
        await database.execute("UPDATE threads SET title='Private title' WHERE id=$1", thread)
        wake = f"/api/push/wake?kind=run.finished&thread={thread}"
        assert (await client.get(wake, headers={"Push-Endpoint": old})).status_code == 403
        headers = {"Push-Endpoint": new}
        assert (await client.get(wake, headers=headers)).status_code == 409
        assert (await client.get(wake + f"&user={uuid4()}", headers=headers)).status_code == 409
        assert (await client.get(wake)).json()["conversationTitle"] is None
        detail = await client.get(wake + f"&user={user.user_id}", headers=headers)
        assert detail.json()["conversationTitle"] == "Private title"
        assert detail.headers["cache-control"] == "no-store"
        for value in [False, True]:
            assert (await client.put(prefix + "/notify", json={"notifies": value})).json() == {
                "notifies": value
            }
            assert (await client.get(prefix + "/notify")).json()["notifies"] is value
        assert (await client.post(path + "/off", json={"endpoint": new})).status_code == 204
        assert (await client.get(wake, headers=headers)).status_code == 403


def test_signing_key_is_read_only_in_its_sealed_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    signing = ec.generate_private_key(ec.SECP256R1())
    private = encode(signing.private_numbers().private_value.to_bytes(32, "big"))
    keys = tmp_path / "vault"
    keys.write_text(encode(os.urandom(32)) + "=", encoding="ascii")
    keys.chmod(0o600)
    target = tmp_path / "push"
    monkeypatch.setenv("DROVER_VAULT_KEYS_FILE", str(keys))
    monkeypatch.setenv("DROVER_PUSH_KEY_FILE", str(target))
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://public.example.test")
    empty = UUID(int=0)
    target.write_bytes(Vault.load().seal(empty, empty, empty, "web_push_signing_key", private))
    target.chmod(0o600)
    loaded = Channel.load()
    assert loaded and loaded.public == Channel(signing, "").public
    # A key left on disk as it is, outside the vault, is refused.
    for bare in (private, private + "\n"):
        target.write_text(bare, encoding="ascii")
        with pytest.raises(ValueError, match="sealed"):
            Channel.load()
    # So is a key sealed for another purpose.
    target.write_bytes(Vault.load().seal(empty, empty, empty, "model_api_key", private))
    with pytest.raises(ValueError):
        Channel.load()
    monkeypatch.delenv("DROVER_PUSH_KEY_FILE")
    assert Channel.load() is None
