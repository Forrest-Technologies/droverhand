"""Standards vector and account/device privacy tests, with no push service traffic."""

import asyncio
import os
import secrets
import stat
import subprocess
import sys
import time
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
from drover.push.jobs import PushQueue
from drover.vault import Vault
from drover.worker.ledger import Claim

# Public RFC 8291 Appendix A test inputs.
PUBLIC = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


async def serve_once(queue: PushQueue, claim: Claim) -> None:
    """Deliver one finished run as the worker does. The stop ends once everything is sent."""
    queue.submit(claim, "completed")
    serving = asyncio.create_task(queue.serve())
    async with asyncio.timeout(30):
        while not queue.pending.empty():  # noqa: ASYNC110 - the queue has no event for this.
            await asyncio.sleep(0.01)
        serving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serving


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
        claim = Claim(
            run=uuid4(),
            space=space,
            thread=UUID(thread),
            bot=bot,
            user=user.user_id,
            audience=user.user_id,
            owner="worker",
            attempt=1,
        )
        queue = PushQueue(app_pool, push)
        tab = uuid4()

        async def focus(active: bool, page: UUID = tab) -> None:
            response = await client.post(
                f"{path}/focus?tab={page}&active={active}", json={"endpoint": new}
            )
            assert response.status_code == 204

        with patch.object(Channel, "send", new_callable=AsyncMock, return_value=204) as send:
            await focus(True)
            await focus(False, uuid4())  # A previous tab blurs after the next tab got focus.
            await serve_once(queue, claim)
            send.assert_not_awaited()
            await focus(False)
            await serve_once(queue, claim)
            send.assert_awaited_once()
            await focus(True)
            await database.execute("UPDATE push_subscriptions SET focused_until=now()")
            await serve_once(queue, claim)
            assert send.await_count == 2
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
    # Neither was replaced by a new key: the operator decides what happens to a stored one.
    assert target.read_bytes().startswith(b"DHV1") and loaded.public != ""
    monkeypatch.delenv("DROVER_PUBLIC_URL")
    assert Channel.load() is None


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "keys"
    folder.mkdir(mode=0o700)
    keys = folder / "vault"
    keys.write_text(encode(os.urandom(32)) + "=", encoding="ascii")
    keys.chmod(0o600)
    monkeypatch.setenv("DROVER_VAULT_KEYS_FILE", str(keys))
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://public.example.test")
    monkeypatch.delenv("DROVER_PUSH_KEY_FILE", raising=False)
    return folder


def test_first_start_makes_the_sealed_push_key_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = _fresh(tmp_path, monkeypatch)
    caplog.set_level("DEBUG")
    first = Channel.load()
    # Beside the vault's keys, sealed under them, and for the service account alone.
    stored = folder / "web-push-keys"
    assert first is not None and sorted(item.name for item in folder.iterdir()) == [
        "vault",
        "web-push-keys",
    ]
    sealed = stored.read_bytes()
    assert sealed.startswith(b"DHV1") and stat.S_IMODE(stored.stat().st_mode) == 0o600
    empty = UUID(int=0)
    private = Vault.load().open(empty, empty, empty, "web_push_signing_key", sealed)
    assert len(decode(private)) == 32 and first.subject == "https://public.example.test"
    # The key is in no log line and no representation.
    assert private not in caplog.text and private not in repr(first)
    assert first.public not in caplog.text
    # Every later start reads the same key and leaves the file as it is.
    again = Channel.load()
    assert again is not None and again.public == first.public
    assert stored.read_bytes() == sealed
    # A named place is used instead when the operator gives one.
    named = tmp_path / "elsewhere"
    monkeypatch.setenv("DROVER_PUSH_KEY_FILE", str(named))
    other = Channel.load()
    assert other is not None and other.public != first.public and named.exists()


def test_processes_starting_together_end_with_one_push_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _fresh(tmp_path, monkeypatch)
    code = (
        "import sys, time\n"
        "from drover.push.channel import Channel\n"
        "time.sleep(max(0, float(sys.argv[1]) - time.time()))\n"
        "print(Channel.load().public)\n"
    )
    start = str(time.time() + 3)
    environment = {
        "PATH": os.environ["PATH"],
        "DROVER_VAULT_KEYS_FILE": os.environ["DROVER_VAULT_KEYS_FILE"],
        "DROVER_PUBLIC_URL": os.environ["DROVER_PUBLIC_URL"],
    }
    started = [
        subprocess.Popen(  # noqa: S603 - this interpreter, on the test's own folder
            [sys.executable, "-c", code, start],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(8)
    ]
    answers = [process.communicate(timeout=60) for process in started]
    assert all(process.returncode == 0 for process in started), answers
    assert len({out for out, _ in answers}) == 1 and answers[0][0].strip()
    # No draft is left behind, and a later start reads the key they all read.
    assert sorted(item.name for item in folder.iterdir()) == ["vault", "web-push-keys"]
    later = Channel.load()
    assert later is not None and later.public.encode() == answers[0][0].strip()


def test_a_push_key_that_cannot_be_stored_or_read_is_never_made_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = _fresh(tmp_path, monkeypatch)
    # Nowhere to write it: push is off and the server still starts.
    blocked = tmp_path / "a-file"
    blocked.write_text("x")
    monkeypatch.setenv("DROVER_PUSH_KEY_FILE", str(blocked / "web-push-keys"))
    assert Channel.load() is None and "cannot write" in caplog.text
    # No public https address: push is off and no key is made.
    monkeypatch.delenv("DROVER_PUSH_KEY_FILE")
    for unusable in ("", "http://public.example.test"):
        monkeypatch.setenv("DROVER_PUBLIC_URL", unusable)
        assert Channel.load() is None
    assert sorted(item.name for item in folder.iterdir()) == ["vault"]
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://public.example.test")
    # Something stored that cannot be read is left exactly as it is, whatever it is.
    stored = folder / "web-push-keys"
    for content in (b"", b"DHV1" + os.urandom(60), b"not a key"):
        stored.write_bytes(content)
        stored.chmod(0o600)
        with pytest.raises(ValueError):
            Channel.load()
        assert stored.read_bytes() == content
    stored.chmod(0o644)
    with pytest.raises(PermissionError):
        Channel.load()
    stored.unlink()
    stored.symlink_to(tmp_path / "nowhere")
    with pytest.raises(OSError):
        Channel.load()
    assert stored.is_symlink() and not (tmp_path / "nowhere").exists()
    assert sorted(item.name for item in folder.iterdir()) == ["vault", "web-push-keys"]


def test_the_push_key_is_opened_with_the_vault_the_server_already_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The vault's keys, and the certificate that may protect them, are read once at start: the
    # push channel is handed the loaded vault and never reads them a second time.
    _fresh(tmp_path, monkeypatch)
    vault = Vault.load()
    first = Channel.load(vault)

    def again(*_: object, **__: object) -> Vault:
        raise AssertionError("the vault's keys were read a second time")

    monkeypatch.setattr(Vault, "load", again)
    loaded = Channel.load(vault)
    assert first is not None and loaded is not None and loaded.public == first.public
