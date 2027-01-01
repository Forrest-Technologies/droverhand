"""Browser focus travels through PostgreSQL to a second server's push worker."""

import secrets
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from isolation_harness import server_dsn
from skill_samples import add_bot
from test_push import AUTH, PUBLIC, serve_once

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.push.channel import Channel
from drover.push.jobs import PushQueue
from drover.worker.ledger import Claim


@pytest.mark.parametrize("scoped", [False, True], ids=["legacy", "conversation"])
async def test_browser_focus_across_servers(
    database: asyncpg.Connection, app_pool: DatabasePool, scoped: bool
) -> None:
    accounts = Accounts(app_pool)
    identity = await accounts.create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    user = identity.user_id
    space = await database.fetchval("SELECT id FROM spaces")
    bot = await add_bot(database, space, user, "Test")
    first, second = uuid4(), uuid4()
    for thread in (first, second):
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
               VALUES($1,$2,$3,$4,$3,'chat')""",
            thread,
            space,
            user,
            bot,
        )

    tickets = Tickets([Fernet.generate_key()])
    channel = Channel(ec.generate_private_key(ec.SECP256R1()), "https://public.example.test")

    def client(pool: DatabasePool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(pool, tickets, push=channel)),
            base_url="https://localhost",
            headers={"Authorization": "Bearer " + tickets.issue("access", identity)},
        )

    dsn = server_dsn(str(await database.fetchval("SELECT current_database()")))
    worker = await DatabasePool.open(
        dsn + ("&" if "?" in dsn else "?") + "role=drover_app", max_size=2
    )
    try:
        async with client(app_pool) as browser, client(worker) as other:
            path = "/api/push/device"
            laptop = "https://notify.example.test/laptop"
            phone = "https://notify.example.test/phone"
            for endpoint in (laptop, phone):
                body = {"endpoint": endpoint, "publicKey": PUBLIC, "authSecret": AUTH}
                assert (await browser.put(path, json=body)).status_code == 204

            async def focus(tab: UUID, active: bool, thread: UUID | None = first) -> int:
                params = {"tab": str(tab), "active": str(active)}
                if scoped and thread is not None:
                    params["threadId"] = str(thread)
                response = await browser.post(
                    f"{path}/focus", params=params, json={"endpoint": laptop}
                )
                return response.status_code

            async def delivered(thread: UUID) -> list[str]:
                claim = Claim(
                    run=uuid4(),
                    space=space,
                    thread=thread,
                    bot=bot,
                    user=user,
                    audience=user,
                    owner="worker",
                    attempt=1,
                )
                with patch.object(
                    Channel, "send", new_callable=AsyncMock, return_value=204
                ) as send:
                    await serve_once(PushQueue(worker, channel), claim)
                    assert all(
                        call.args[3:] == (user, "run.finished", thread)
                        for call in send.await_args_list
                    )
                    return sorted(call.args[0] for call in send.await_args_list)

            old, current = uuid4(), uuid4()
            both = [laptop, phone]
            assert await delivered(second) == both
            assert await focus(old, True) == 204
            assert await focus(current, True) == 204
            assert await focus(old, False) == 204
            assert await delivered(first) == [phone]
            assert await delivered(second) == (both if scoped else [phone])
            if scoped:
                # This tab moved to another conversation before an older blur arrived.
                assert await focus(current, True, second) == 204
                assert await focus(current, False, first) == 204
                assert await delivered(first) == both
                assert await delivered(second) == [phone]

                other_user = await accounts._create(
                    f"{uuid4()}@example.test",
                    "Other",
                    secrets.token_urlsafe(24),
                    first=False,
                    terms=None,
                )
                other_space = await database.fetchval(
                    "SELECT space_id FROM memberships WHERE user_id=$1", other_user.user_id
                )
                other_bot = await add_bot(database, other_space, other_user.user_id, "Other")
                hidden, foreign = uuid4(), uuid4()
                for blocked, denied_space, denied_bot, shared in (
                    (hidden, space, bot, False),
                    (foreign, other_space, other_bot, True),
                ):
                    await database.execute(
                        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
                           VALUES($1,$2,CASE WHEN $5 THEN sys.everyone() ELSE $3 END,$4,$3,'chat')""",
                        blocked,
                        denied_space,
                        other_user.user_id,
                        denied_bot,
                        shared,
                    )
                    assert await focus(old, True, blocked) == 404
                assert await focus(old, True, uuid4()) == 404
                response = await browser.post(
                    f"{path}/focus?tab={old}&active=true&threadId=invalid",
                    json={"endpoint": laptop},
                )
                assert response.status_code == 400
                assert await delivered(second) == [phone]
                assert await focus(current, False, second) == 204
                assert await delivered(second) == both

                # A legacy heartbeat replaces a scoped lease on the same subscription.
                assert await focus(old, True, second) == 204
                assert await focus(current, True, None) == 204
                assert await delivered(first) == [phone]
                assert await delivered(second) == [phone]
            assert await focus(current, False, None) == 204
            assert await delivered(first) == both
            assert await focus(current, True) == 204
            assert await delivered(first) == [phone]
            await database.execute(
                "UPDATE push_subscriptions SET focused_until=now() WHERE user_id=$1 AND endpoint=$2",
                user,
                laptop,
            )
            assert await delivered(first) == both
            if scoped:
                await database.execute(
                    "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, user
                )
                assert await focus(current, True) == 404
                assert await delivered(first) == []
                await database.execute(
                    "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
                    uuid4(),
                    space,
                    user,
                )
            assert (await browser.post(path + "/off", json={"endpoint": laptop})).status_code == 204
            assert (await other.post("/api/sign-out")).status_code == 204
            assert await focus(old, True) == 401
            assert await delivered(second) == [phone]
            await database.execute(
                "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, user
            )
            assert await delivered(second) == []
    finally:
        await worker.close()
