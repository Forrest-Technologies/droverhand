"""Chat send idempotency: one request identity, one stored effect."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings


async def _ready(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> tuple[httpx.AsyncClient, Identity, UUID, UUID, str]:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, file_settings=FileSettings(tmp_path))
    account = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Example','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
             model,sandbox_policy,status,depth,created_by_user_id)
           VALUES ($1,$2,'Example','example','','',$3,'example','none','active',0,$4)""",
        bot,
        space,
        connection,
        account.user_id,
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", account)},
    )
    thread = (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
    return client, account, space, bot, f"/api/spaces/{space}/threads/{thread}/messages"


async def test_same_key_replays_one_send_and_a_fresh_key_repeats_the_text(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        key = str(uuid4())
        first = await client.post(path, json={"text": "Hello"}, headers={"Idempotency-Key": key})
        again = await client.post(path, json={"text": "Hello"}, headers={"Idempotency-Key": key})
        assert first.status_code == again.status_code == 202
        assert first.json()["message"]["id"] == again.json()["message"]["id"]
        assert first.json()["run"]["id"] == again.json()["run"]["id"]
        assert first.headers["location"] == again.headers["location"]
        repeat = await client.post(
            path, json={"text": "Hello"}, headers={"Idempotency-Key": str(uuid4())}
        )
        assert repeat.status_code == 202
        assert repeat.json()["message"]["id"] != first.json()["message"]["id"]
        listed = (await client.get(path)).json()
        assert [row["parts"][0]["text"] for row in listed] == ["Hello", "Hello"]
        assert await database.fetchval("SELECT count(*) FROM messages WHERE role='user'") == 2
        assert await database.fetchval("SELECT count(*) FROM runs") == 1
    finally:
        await client.aclose()


async def test_legacy_clients_without_a_key_still_store_each_post(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        first = await client.post(path, json={"text": "Hello"})
        second = await client.post(path, json={"text": "Hello"})
        assert first.status_code == second.status_code == 202
        assert first.json()["message"]["id"] != second.json()["message"]["id"]
        assert await database.fetchval("SELECT count(*) FROM message_send_keys") == 0
    finally:
        await client.aclose()


async def test_same_key_with_a_different_payload_fails_closed(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        key = str(uuid4())
        first = await client.post(path, json={"text": "Hello"}, headers={"Idempotency-Key": key})
        clash = await client.post(path, json={"text": "Other"}, headers={"Idempotency-Key": key})
        assert first.status_code == 202
        assert clash.status_code == 409
        body = clash.json()
        assert "Hello" not in str(body)
        assert first.json()["message"]["id"] not in str(body)
        assert await database.fetchval("SELECT count(*) FROM messages WHERE role='user'") == 1
    finally:
        await client.aclose()


async def test_invalid_request_identity_is_refused(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        refused = await client.post(
            path, json={"text": "Hello"}, headers={"Idempotency-Key": "not-a-uuid"}
        )
        assert refused.status_code == 400
        assert await database.fetchval("SELECT count(*) FROM messages") == 0
    finally:
        await client.aclose()


async def test_concurrent_retries_store_one_message(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        key = str(uuid4())
        left, right = await asyncio.gather(
            client.post(path, json={"text": "Hello"}, headers={"Idempotency-Key": key}),
            client.post(path, json={"text": "Hello"}, headers={"Idempotency-Key": key}),
        )
        assert left.status_code == right.status_code == 202
        assert left.json()["message"]["id"] == right.json()["message"]["id"]
        assert await database.fetchval("SELECT count(*) FROM messages WHERE role='user'") == 1
        assert await database.fetchval("SELECT count(*) FROM runs") == 1
    finally:
        await client.aclose()


async def test_queue_and_steer_replays_do_not_store_a_second_pending_message(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        first = await client.post(path, json={"text": "Hello"})
        assert first.status_code == 202
        steer_key, queue_key = str(uuid4()), str(uuid4())
        steer = await client.post(
            path, json={"text": "Steer"}, headers={"Idempotency-Key": steer_key}
        )
        queued = await client.post(
            path,
            json={"text": "Queue", "whenBusy": "queue"},
            headers={"Idempotency-Key": queue_key},
        )
        steer_again = await client.post(
            path, json={"text": "Steer"}, headers={"Idempotency-Key": steer_key}
        )
        queue_again = await client.post(
            path,
            json={"text": "Queue", "whenBusy": "queue"},
            headers={"Idempotency-Key": queue_key},
        )
        busy_clash = await client.post(
            path,
            json={"text": "Queue", "whenBusy": "steer"},
            headers={"Idempotency-Key": queue_key},
        )
        assert steer.json()["message"]["steers"]
        assert not queued.json()["message"]["steers"]
        assert queued.json()["message"]["steerableRunId"] == first.json()["run"]["id"]
        assert steer_again.json()["message"]["id"] == steer.json()["message"]["id"]
        assert queue_again.json()["message"]["id"] == queued.json()["message"]["id"]
        assert busy_clash.status_code == 409
        pending = [row for row in (await client.get(path)).json() if row["position"] is None]
        assert [row["parts"][0]["text"] for row in pending] == ["Steer", "Queue"]
    finally:
        await client.aclose()


async def test_replay_after_delete_does_not_return_or_recreate_the_message(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, space, _bot, path = await _ready(database, app_pool, tmp_path)
    try:
        key = str(uuid4())
        first = await client.post(path, json={"text": "Secret"}, headers={"Idempotency-Key": key})
        message_id = first.json()["message"]["id"]
        thread = path.split("/threads/")[1].split("/")[0]
        cancelled = await client.post(
            f"/api/spaces/{space}/runs/{first.json()['run']['id']}/cancel"
        )
        assert cancelled.status_code == 200
        removed = await client.delete(f"{path}/{message_id}")
        assert removed.status_code == 200
        replay = await client.post(path, json={"text": "Secret"}, headers={"Idempotency-Key": key})
        assert replay.status_code == 409
        assert "Secret" not in replay.text
        assert message_id not in replay.text
        visible = (await client.get(path)).json()
        assert all(row["id"] != message_id for row in visible)
        assert (
            await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1 AND role='user'", UUID(thread)
            )
            == 1
        )
    finally:
        await client.aclose()


async def test_another_user_or_space_cannot_reuse_or_read_a_send_key(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, file_settings=FileSettings(tmp_path))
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
    other_space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", member.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Example','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
             model,sandbox_policy,status,depth,created_by_user_id)
           VALUES ($1,$2,'Example','example','','',$3,'example','none','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    other_connection, other_bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Other','openai_compatible','none','space','ready')""",
        other_connection,
        other_space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
             model,sandbox_policy,status,depth,created_by_user_id)
           VALUES ($1,$2,'Other','other','','',$3,'example','none','active',0,$4)""",
        other_bot,
        other_space,
        other_connection,
        member.user_id,
    )
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", owner)},
        ) as owner_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", member)},
        ) as member_client,
    ):
        thread = (await owner_client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()[
            "id"
        ]
        path = f"/api/spaces/{space}/threads/{thread}/messages"
        key = str(uuid4())
        first = await owner_client.post(
            path, json={"text": "Owner"}, headers={"Idempotency-Key": key}
        )
        hidden = await member_client.post(
            path, json={"text": "Owner"}, headers={"Idempotency-Key": key}
        )
        assert first.status_code == 202
        assert hidden.status_code == 404
        assert "Owner" not in hidden.text
        await database.execute(
            "UPDATE threads SET audience_user_id='00000000-0000-0000-0000-000000000000' WHERE id=$1",
            UUID(thread),
        )
        member_send = await member_client.post(
            path, json={"text": "Member"}, headers={"Idempotency-Key": key}
        )
        owner_again = await owner_client.post(
            path, json={"text": "Owner"}, headers={"Idempotency-Key": key}
        )
        assert member_send.status_code == 202
        assert member_send.json()["message"]["id"] != first.json()["message"]["id"]
        assert owner_again.json()["message"]["id"] == first.json()["message"]["id"]
        assert (
            await database.fetchval(
                "SELECT count(*) FROM message_send_keys WHERE request_key=$1", UUID(key)
            )
            == 2
        )
        other_thread = (
            await member_client.put(f"/api/spaces/{other_space}/bots/{other_bot}/main-thread")
        ).json()["id"]
        other = await member_client.post(
            f"/api/spaces/{other_space}/threads/{other_thread}/messages",
            json={"text": "Elsewhere"},
            headers={"Idempotency-Key": key},
        )
        assert other.status_code == 202
        stolen = await owner_client.post(
            f"/api/spaces/{other_space}/threads/{other_thread}/messages",
            json={"text": "Elsewhere"},
            headers={"Idempotency-Key": key},
        )
        assert stolen.status_code == 404
        assert "Elsewhere" not in stolen.text


async def test_text_the_database_cannot_hold_is_refused_and_stores_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, _account, space, bot, path = await _ready(database, app_pool, tmp_path)
    try:
        for refused in (
            await client.post(path, json={"text": "Hel\x00lo"}),
            await client.post(
                f"/api/spaces/{space}/bots/{bot}/threads", json={"title": "Sam\x00ple"}
            ),
        ):
            assert refused.status_code == 400, refused.text
            assert refused.headers["content-type"] == "application/problem+json"
        assert await database.fetchval("SELECT count(*) FROM messages") == 0
        assert (await client.post(path, json={"text": "Hello"})).status_code == 202
    finally:
        await client.aclose()


@pytest.mark.parametrize("keyed", [False, True])
async def test_a_conversation_opened_with_a_file_alone_is_named_by_its_first_words(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path, keyed: bool
) -> None:
    client, _account, space, bot, _path = await _ready(database, app_pool, tmp_path)
    try:
        thread = (await client.post(f"/api/spaces/{space}/bots/{bot}/threads", json={})).json()
        path = f"/api/spaces/{space}/threads/{thread['id']}/messages"
        uploaded = await client.post(
            f"/api/spaces/{space}/threads/{thread['id']}/files?name=notes.txt", content=b"Notes"
        )
        assert uploaded.status_code == 201, uploaded.text

        async def send(body: dict[str, object]) -> str | None:
            headers = {"Idempotency-Key": str(uuid4())} if keyed else {}
            sent = await client.post(path, json=body, headers=headers)
            assert sent.status_code == 202, sent.text
            await database.execute("UPDATE runs SET status='completed',finished_at=now()")
            title: str | None = await database.fetchval(
                "SELECT title FROM threads WHERE id=$1", UUID(thread["id"])
            )
            return title

        assert await send({"text": "", "fileIds": [uploaded.json()["id"]]}) is None
        assert await send({"text": "Read my notes"}) == "Read my notes"
        assert await send({"text": "And again"}) == "Read my notes"
    finally:
        await client.aclose()
