import asyncio
import secrets
import time
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from test_run_stream import until

from drover.accounts.credentials import Identity, Tickets, hash_password, verify_password
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem


def test_identity_records() -> None:
    password = secrets.token_urlsafe(24)
    hashed = hash_password(password)
    assert verify_password(password, hashed)
    assert not verify_password(password[::-1], hashed)
    for invalid in ("", "!", "abcdefgh", "a" * 2000):
        assert not verify_password(password, invalid)


def test_native_ticket_generations_and_legacy_tokens() -> None:
    key = Fernet.generate_key()
    tickets = Tickets([key])
    identity = Identity(uuid4(), uuid4(), secrets.token_hex(20), 7)
    assert tickets.read("access", tickets.issue("access", identity)) == identity
    assert tickets.read("refresh", tickets.issue("refresh", identity)) == identity
    legacy = (
        Fernet(key)
        .encrypt(
            f"refresh:{identity.user_id.hex}:{identity.session_id.hex}:{identity.stamp}".encode()
        )
        .decode()
        .rstrip("=")
    )
    assert tickets.read("refresh", legacy) == Identity(
        identity.user_id, identity.session_id, identity.stamp
    )
    assert tickets.read("session", tickets.issue("session", identity)) == Identity(
        identity.user_id, identity.session_id, identity.stamp
    )


async def test_session_lifecycle(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    user = uuid4()
    email = f"{user}@example.test"
    password = secrets.token_urlsafe(20)
    app = create_app(app_pool, Tickets([Fernet.generate_key()]))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        assert (await client.get("/health/live")).text == "Healthy"
        assert (await client.get("/health/ready")).text == "Healthy"
        assert (await client.get("/api/setup/")).json() == {"requiresCode": True}
        await database.execute(
            """INSERT INTO users(id,email,normalized_email,user_name,normalized_user_name,
                    password_hash,security_stamp,email_confirmed,phone_number_confirmed,
                    two_factor_enabled,lockout_enabled,access_failed_count)
                VALUES ($1,$2::text,upper($2),$2,upper($2),$3,$4,false,false,false,true,0)""",
            user,
            email,
            hash_password(password),
            secrets.token_hex(16),
        )
        await database.execute("INSERT INTO user_profiles VALUES ($1,'Sample')", user)
        assert (await client.get("/api/setup")).status_code == 404
        assert (await client.get("/api/session")).status_code == 401
        credentials = {"email": email, "password": password}
        assert (await client.post("/api/sign-in", json=credentials)).status_code == 400
        token = await client.get("/api/antiforgery")
        assert token.status_code == 204
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        signed = await client.post("/api/sign-in", json=credentials, headers=headers)
        assert signed.status_code == 200
        expected = {"userId": str(user), "displayName": "Sample", "email": email, "spaces": []}
        assert signed.json() == expected
        assert signed.headers["cache-control"] == "no-store"
        assert (await client.get("/api/session")).json() == expected
        assert (await client.post("/api/native/session", headers=headers)).status_code == 400
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        native = (await client.post("/api/native/session", headers=headers)).json()
        assert native["expiresIn"] == 600
        refresh = {"refreshToken": native["refreshToken"]}
        bearer = {"Authorization": "Bearer " + native["accessToken"]}
        assert (await client.get("/api/session", headers=bearer)).json() == expected
        assert (await client.post("/api/native/refresh", json=refresh)).status_code == 200
        invalid = {"Authorization": "Bearer " + native["refreshToken"]}
        assert (await client.get("/api/session", headers=invalid)).status_code == 401
        assert (await client.post("/api/sign-out", headers=bearer)).status_code == 204
        assert (await client.get("/api/session", headers=bearer)).status_code == 401
        assert (await client.post("/api/native/refresh", json=refresh)).status_code == 401


async def test_first_account(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    code = secrets.token_hex(6).upper()
    app = create_app(app_pool, Tickets([Fernet.generate_key()]), setup_code=code)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        await client.get("/api/antiforgery")
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        setup = {
            "email": f"{uuid4()}@example.test",
            "displayName": "Sample",
            "password": secrets.token_urlsafe(20),
        }
        assert (await client.post("/api/setup", json=setup, headers=headers)).status_code == 403
        setup["setupCode"] = code
        result = await client.post("/api/setup", json=setup, headers=headers)
        assert result.status_code == 201
        space = result.json()["spaces"][0]
        assert space["role"] == "owner"
        path = "/api/spaces/" + space["id"]
        assert (await client.get(path)).json() == space
        assert (await client.get(path + "/bots")).status_code == 200
        assert (await client.get(f"/api/spaces/{uuid4()}/bots")).status_code == 404
        # Without the antiforgery token a member is refused for that, and anyone else learns
        # only that the space is not there.
        unproven = f"/bots/{uuid4()}/main-thread"
        assert (await client.put(path + unproven)).status_code == 400
        assert (await client.put(f"/api/spaces/{uuid4()}{unproven}")).status_code == 404
        assert (await client.get(path + "/secrets")).json() == []
        assert (await client.get(f"/api/spaces/{uuid4()}")).status_code == 404
        assert (
            await database.fetchval("SELECT count(*) FROM tools WHERE source_kind='builtin'") == 64
        )
        assert (await client.get("/api/setup")).status_code == 404
        assert (await client.get("/api/agent-runtimes")).json()[0]["kind"] == "built_in"
        assert any(z["id"] == "UTC" for z in (await client.get("/api/time-zones")).json())


async def test_password_and_single_use_recovery(app_pool: DatabasePool) -> None:
    from drover.accounts.service import Accounts

    service = Accounts(app_pool)
    email = f"{uuid4()}@example.test"
    first, second, third = (secrets.token_urlsafe(24) for _ in range(3))
    alice = await service.create_first(email, "Sample", first)
    other = await service.sign_in(email, first, None)
    assert other
    changed = await service.change_password(alice, first, second)
    assert await service.current(changed)
    assert not await service.current(other)
    assert not await service.current(alice)
    code = await service.issue_reset(email)
    assert code
    with pytest.raises(Problem):
        await service.redeem_reset(email, code[::-1], third)
    await service.redeem_reset(email, code, third)
    assert not await service.current(changed)
    with pytest.raises(Problem):
        await service.redeem_reset(email, code, second)
    assert await service.sign_in(email, third, None)


async def test_native_refresh_rotation_and_absolute_expiry(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    email = f"{uuid4()}@example.test"
    password = secrets.token_urlsafe(24)
    identity = await accounts.create_first(email, "Sample", password)
    first = await accounts.start_native_session(identity)
    assert first and first.refresh_generation == 1
    rotations = await asyncio.gather(accounts.rotate_refresh(first), accounts.rotate_refresh(first))
    assert all(item and item.refresh_generation == 2 for item in rotations)
    current = rotations[0]
    assert current
    assert (
        await database.fetchval(
            "SELECT refresh_generation FROM user_sessions WHERE id=$1", identity.session_id
        )
        == 2
    )
    assert not await database.fetchval(
        "SELECT refresh_confirmed FROM user_sessions WHERE id=$1", identity.session_id
    )
    assert (await accounts.check_session(first, confirm_refresh=True))[0]
    assert not await database.fetchval(
        "SELECT refresh_confirmed FROM user_sessions WHERE id=$1", identity.session_id
    )
    assert (await accounts.check_session(current, confirm_refresh=True))[0]
    assert await database.fetchval(
        "SELECT refresh_confirmed FROM user_sessions WHERE id=$1", identity.session_id
    )
    assert await accounts.rotate_refresh(first) is None
    assert not await accounts.current(current)

    renewed = await accounts.sign_in(email, password, None)
    assert renewed
    await database.execute(
        """UPDATE user_sessions SET created_at=now() - interval '15 days',last_seen_at=now()
           WHERE id=$1""",
        renewed.session_id,
    )
    assert not await accounts.current(renewed)
    assert await accounts.start_native_session(renewed) is None


async def test_a_renewal_is_kept_only_for_a_session_that_is_still_good(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    identity = await accounts.create_first(
        f"{uuid4()}@example.test", "Sample", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")

    async def seen(age: str, created: str = "1 hour") -> None:
        await database.execute(
            """UPDATE user_sessions SET last_seen_at=now()-$1::text::interval,
                                        created_at=now()-$2::text::interval""",
            age,
            created,
        )

    async def renewed() -> bool:
        return bool(
            await database.fetchval(
                "SELECT last_seen_at > now()-interval '1 minute' FROM user_sessions"
            )
        )

    await seen("1 hour")
    assert await accounts.check_session(identity, space=space) == (True, "owner")
    assert not await renewed()
    assert await accounts.check_session(identity, space=uuid4(), renew=True) == (True, None)
    assert await renewed()

    # The stamp changed (a new password), so this cookie no longer counts.
    await seen("1 hour")
    stale = Identity(identity.user_id, identity.session_id, "0" * 40)
    assert await accounts.check_session(stale, space=space, renew=True) == (False, None)
    assert not await renewed()

    # Another session's id, and another person's.
    for other in (
        Identity(identity.user_id, uuid4(), identity.stamp),
        Identity(uuid4(), identity.session_id, identity.stamp),
    ):
        assert await accounts.check_session(other, space=space, renew=True) == (False, None)
        assert not await renewed()

    # A renewal never brings back a session that ran out.
    for age, created in (("15 days", "1 hour"), ("1 hour", "15 days")):
        await seen(age, created)
        assert await accounts.check_session(identity, space=space, renew=True) == (False, None)
        assert not await renewed()


async def test_a_renewal_that_meets_a_sign_out_is_not_signed_in(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    identity = await accounts.create_first(
        f"{uuid4()}@example.test", "Sample", secrets.token_urlsafe(24)
    )

    async def held() -> bool:
        return bool(
            await database.fetchval(
                """SELECT count(*) FROM pg_stat_clear_snapshot(),pg_stat_activity
                   WHERE wait_event_type='Lock' AND query LIKE '%user_sessions%'
                     AND datname=current_database()"""
            )
        )

    async with asyncio.timeout(30):
        async with database.transaction():
            await database.execute("DELETE FROM user_sessions")
            check = asyncio.create_task(accounts.check_session(identity, renew=True))
            await until(held)
        assert await check == (False, None)


async def test_legacy_refresh_and_second_native_exchange(app_pool: DatabasePool) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    identity = await accounts.create_first(
        f"{uuid4()}@example.test", "Sample", secrets.token_urlsafe(24)
    )
    legacy = await accounts.rotate_refresh(identity)
    assert legacy and legacy.refresh_generation == 1
    assert (await accounts.check_session(legacy, confirm_refresh=True))[0]
    second = await accounts.start_native_session(identity)
    assert second and second.refresh_generation == 2
    retry = await accounts.rotate_refresh(legacy)
    assert retry and retry.refresh_generation == 2
    assert (await accounts.check_session(second, confirm_refresh=True))[0]
    assert await accounts.rotate_refresh(legacy) is None
    assert not await accounts.current(second)


async def test_reset_code_storage_and_attempt_limit(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    email = f"{uuid4()}@example.test"
    first = secrets.token_urlsafe(24)
    identity = await accounts.create_first(email, "Sample", first)
    code = await accounts.issue_reset(email)
    assert code
    stored = await database.fetchval(
        """SELECT value FROM user_tokens WHERE user_id=$1 AND login_provider='Drover'
           AND name='PasswordReset'""",
        identity.user_id,
    )
    assert len(stored.split(":")) == 4
    assert code.replace("-", "") not in stored
    for _ in range(5):
        with pytest.raises(Problem):
            await accounts.redeem_reset(email, code[::-1], secrets.token_urlsafe(24))
    with pytest.raises(Problem):
        await accounts.redeem_reset(email, code, secrets.token_urlsafe(24))
    assert (
        await database.fetchval(
            """SELECT value FROM user_tokens WHERE user_id=$1 AND login_provider='Drover'
               AND name='PasswordReset'""",
            identity.user_id,
        )
        is None
    )


async def test_preferences(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    from drover.accounts.service import Accounts

    tickets = Tickets([Fernet.generate_key()])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Person", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        look = "/api/account/appearance"
        assert (await client.get(look)).status_code == 404
        assert (await client.put(look, json={"themeId": "1", "mode": "light"})).status_code == 400
        assert (
            await client.put(look, json={"themeId": "test-theme", "mode": "black"})
        ).status_code == 204
        assert (await client.get(look)).json() == {
            "themeId": "test-theme",
            "mode": "black",
            "accent": "theme",
            "liveness": "trail-ticker",
        }
        style = "/api/account/style"
        assert (await client.put(style, json={"text": "🌻" * 2001})).status_code == 400
        assert (await client.put(style, json={"text": " Brief "})).status_code == 204
        assert (await client.get(style)).json() == {"text": "Brief"}
        assert (await client.put(style, json={})).status_code == 204
        assert (await client.get(style)).json() == {"text": ""}
        path = f"/api/spaces/{space}/instructions"
        secret_text = secrets.token_urlsafe(20)
        block = {"name": "Example", "text": secret_text}
        assert (await client.put(path, json={"blocks": [block, block]})).status_code == 400
        saved = (
            await client.put(path, json={"blocks": [block], "defaultStyle": "Friendly"})
        ).json()
        assert saved["blocks"][0]["id"]
        assert saved["blocks"][0]["enabled"]
        assert (await client.get(path)).json() == saved
        assert secret_text not in await database.fetchval(
            "SELECT data FROM audit_log WHERE action='space.instructions_changed'"
        )
        assert (await client.put(path, json={"blocks": []})).json() == {
            "defaultStyle": "Friendly",
            "blocks": [],
        }
        assert (await client.put(path, json=saved)).status_code == 400


async def test_cookie_renewal_and_recovery_wire(
    app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    email = f"{uuid4()}@example.test"
    first, second, third = (secrets.token_urlsafe(20) for _ in range(3))
    identity = await accounts.create_first(email, "User", first)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        cookie = "__Host-Drover.Session"
        await client.get("/api/antiforgery")
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        signed = await client.post(
            "/api/sign-in", headers=headers, json={"email": email, "password": first}
        )
        assert signed.status_code == 200
        initial = client.cookies[cookie]
        assert (await client.get("/api/model-provider-kinds")).status_code == 200
        assert client.cookies[cookie] == initial
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 301)
        assert (await client.get("/api/session")).status_code == 200
        assert client.cookies[cookie] != initial
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        change = {"currentPassword": first, "newPassword": second}
        assert (await client.post("/api/account/password", json=change)).status_code == 400
        updated = await client.post("/api/account/password", headers=headers, json=change)
        assert updated.status_code == 204
        assert not await accounts.current(identity)
        assert (await client.get("/api/session")).status_code == 200
        code = await accounts.issue_reset(email)
        assert code
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        body = {"email": email, "code": code, "newPassword": third}
        assert (
            await client.post("/api/password-reset", headers=headers, json=body)
        ).status_code == 204
        assert (await client.get("/api/session")).status_code == 401
        await client.get("/api/antiforgery")
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        assert (
            await client.post("/api/password-reset", headers=headers, json=body)
        ).status_code == 400
        assert await accounts.sign_in(email, third, None)


async def test_bot_reads_recheck_session_and_membership(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.accounts.service import Accounts

    accounts = Accounts(app_pool)
    tickets = Tickets([Fernet.generate_key()])
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    user = await accounts.register(
        f"{uuid4()}@example.test", "Person", secrets.token_urlsafe(24), None
    )
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with scope.begin() as work:
        await work.connection.execute("UPDATE spaces SET kind='shared' WHERE id=$1", space)
        await work.connection.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
            uuid4(),
            space,
            user.user_id,
        )
        await work.commit()
    path = f"/api/spaces/{space}/bots"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        assert (await client.get(path)).status_code == 200
        assert (await client.get(f"/api/spaces/{uuid4()}/bots")).status_code == 404
        async with scope.begin() as work:
            await work.connection.execute(
                "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
                space,
                user.user_id,
            )
            await work.commit()
        assert (await client.get(f"{path}/{uuid4()}/definition")).status_code == 403
        async with scope.begin() as work:
            await work.connection.execute(
                "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, user.user_id
            )
            await work.commit()
        assert (await client.get(path)).status_code == 404
        await accounts.end(user)
        assert (await client.get(path)).status_code == 401
