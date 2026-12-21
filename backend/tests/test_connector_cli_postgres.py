"""Exercise the installed connector protocol against loopback HTTP and real tenant storage."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import uvicorn
from cryptography.fernet import Fernet
from test_connectors_postgres import _app, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.connector_cli.api import ConnectorApi
from drover.connector_cli.models import JobOutcome
from drover.connector_cli.store import FileTokenStore
from drover.connectors import ConnectorBroker, ScreenPreviews
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.policy import DEFAULT


async def test_cli_round_trip(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database)
    previews = ScreenPreviews()
    broker = ConnectorBroker(app_pool, previews)
    owner = Identity(seed.owner, uuid4(), "owner")
    app = _app(app_pool, Tickets([Fernet.generate_key()]), owner, previews, broker)
    server = uvicorn.Server(
        uvicorn.Config(app, lifespan="off", ws="none", log_config=None, timeout_graceful_shutdown=2)
    )
    service = Connectors(app_pool, DEFAULT)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("Connector test server did not start.")
                    await asyncio.sleep(0.01)
            tokens = FileTokenStore(tmp_path / "config" / "credential.json")
            pairing = await service.create_pairing(seed.space, seed.owner)
            async with ConnectorApi(origin, tokens) as cli:
                paired = await cli.pair(pairing.code, "Desktop", "linux", "1.0")
            async with ConnectorApi(origin, tokens) as cli:
                await cli.send_state(
                    {
                        "folders": [{"name": "Work", "path": str(tmp_path)}],
                        "agents": [],
                        "version": "1.0",
                        "allowShared": False,
                        "allowRoutines": False,
                    }
                )
                rotated = await tokens.load()
                assert rotated and rotated.refresh_token != paired.refresh_token
                await database.execute(
                    """UPDATE runs SET status='running',lease_owner='test',
                       lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
                    seed.run,
                )
                await database.execute(
                    "UPDATE tool_calls SET status='running' WHERE id=$1", seed.call
                )
                job = await broker.queue(
                    seed.space,
                    seed.owner,
                    UUID(paired.connector_id),
                    seed.call,
                    "run",
                    {"command": "true", "timeoutSeconds": 1},
                    bot_id=seed.bot,
                )
                async with asyncio.timeout(5):
                    assignment = await cli.claim()
                assert assignment and UUID(assignment.id) == job
                assert await cli.heartbeat(assignment)
                await cli.result(assignment, JobOutcome({"exitCode": 0}, False))
                answer = await broker.wait_result(seed.space, seed.owner, job, timeout_seconds=2)
                assert answer and answer.result == {"exitCode": 0}
                await cli.remove_self()
                assert await tokens.load() is None
        finally:
            server.should_exit = True
            await serving
