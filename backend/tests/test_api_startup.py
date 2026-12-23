"""Startup and recovery at the API boundary."""

import asyncio
import os
import secrets
from pathlib import Path

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from starlette.types import Message

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.config import secret
from drover.data import DatabasePool
from drover.policy import Policy
from drover.startup import SetupCode
from drover.status import CHANNEL, SchedulerStatus


@pytest.mark.parametrize("setting", ["Database__AppPassword", "DROVER_SETUP_CODE"])
def test_operator_file_permissions(
    setting: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value = secrets.token_hex(12).upper()
    path = tmp_path / "input"
    key = setting + "File"
    monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv(key, str(path))

    def read() -> str:
        if setting == "DROVER_SETUP_CODE":
            return SetupCode.load({key: str(path)}).value
        return secret(setting)

    path.write_text(value + "\n")
    path.chmod(0o600)
    assert read() == value
    for mode in (0o640, 0o604):
        path.chmod(mode)
        with pytest.raises(PermissionError):
            read()
    path.chmod(0o600)
    target = path.rename(tmp_path / "target")
    path.symlink_to(target)
    with pytest.raises(OSError):
        read()
    path.unlink()
    os.mkfifo(path)
    with pytest.raises(PermissionError):
        read()
    path.unlink()
    path.write_bytes(b"x" * 4097)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="length"):
        read()


async def test_schema_gate_recovers_and_hosted_startup_releases_connection(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    policy = Policy.load({"Drover__Policy__Rules__SpaceAdminsSeeServerStatus": "false"})
    app = create_app(app_pool, Tickets([Fernet.generate_key()]), policy=policy, schema_ready=False)
    pool = app_pool.raw_pool
    async with app.router.lifespan_context(app):
        assert pool.get_idle_size() == pool.get_size()
        sent: list[Message] = []

        async def unexpected_read() -> Message:
            raise AssertionError("The schema gate should reject before reading")

        async def record(message: Message) -> None:
            sent.append(message)

        await app({"type": "websocket", "path": "/api/stream"}, unexpected_read, record)
        assert sent == [{"type": "websocket.close", "code": 1013}]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client:
            assert (await client.get("/health/live")).status_code == 200
            assert (await client.get("/api/unknown")).status_code == 503
            assert (await client.get("/health/ready")).status_code == 200
            assert (await client.get("/api/unknown")).status_code == 404
            await database.execute("DELETE FROM sys.python_migrations")
            assert (await client.get("/health/ready")).status_code == 503
            assert (await client.get("/api/unknown")).status_code == 503
            await database.execute(
                "INSERT INTO sys.python_migrations (migration_id) VALUES ('future')"
            )
            assert (await client.get("/health/ready")).status_code == 503
            assert (await client.get("/api/unknown")).status_code == 503


async def test_scheduler_passes_are_heard_again_after_the_listening_connection_drops(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard = asyncio.Event()

    def receive(*_: object) -> None:
        heard.set()

    monkeypatch.setattr(SchedulerStatus, "receive", receive)
    monkeypatch.setattr("drover.status.RECONNECT_SECONDS", 0.01, raising=False)

    async def listener() -> int | None:
        found: int | None = await database.fetchval(
            """SELECT pid FROM pg_stat_activity
                WHERE datname=current_database() AND query LIKE 'LISTEN %' || $1 || '%'""",
            CHANNEL,
        )
        return found

    app = create_app(app_pool, Tickets([Fernet.generate_key()]))
    async with app.router.lifespan_context(app), asyncio.timeout(5):
        while (first := await listener()) is None:
            pass
        await database.execute("SELECT pg_terminate_backend($1)", first)
        while await listener() in {None, first}:
            pass
        # The session shows the statement before it has taken effect.
        while not heard.is_set():
            await database.execute("SELECT pg_notify($1,'ok')", CHANNEL)
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()
