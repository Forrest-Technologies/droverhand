"""Use real tenant roles and a recording transport with no network access."""

import json
from dataclasses import dataclass, field
from uuid import UUID

import asyncpg
from test_image_tool import _seed

from drover.data import DatabasePool
from drover.memory.honcho import Honcho, workspace
from drover.providers.transport import SecureTransport
from drover.worker.feed import MemoryFeed


@dataclass(frozen=True, slots=True)
class Recording(Honcho):
    requests: list[tuple[str, object]] = field(default_factory=list)

    async def send(
        self, path: str, body: object | None = None, *, missing_ok: bool = False
    ) -> object:
        self.requests.append((path, body))
        return {"representation": "Likes peaches."}


async def test_private_memory_is_scoped_and_tainted(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, reply, _ = await _seed(database)
    async with SecureTransport("https://example.invalid", allow_private_network=False) as transport:
        provider = Recording(transport)
        feed = MemoryFeed(app_pool, provider)
        assert await feed.recall(c) == ""
        assert not provider.requests
        await database.execute(
            """UPDATE bots SET memory_settings='{"enabled":true}' WHERE id=$1""", c.bot
        )
        assert "peaches" in await feed.recall(c)
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", c.run)
        root = workspace(c.space, c.user)
        assert provider.requests[0][0] == f"{root}/peers/{c.bot.hex}/representation"
        assert json.loads(json.dumps(provider.requests[0][1]))["filters"] == {
            "session_id": [c.thread.hex]
        }
        await database.execute(
            """UPDATE runs SET status='completed',finished_at=now(),lease_owner=NULL,
                    lease_expires_at=NULL WHERE id=$1""",
            c.run,
        )
        await database.execute(
            """UPDATE messages SET parts='[{"type":"text","text":"private reply"}]' WHERE id=$1""",
            reply,
        )
        await feed.remember(c)
        assert len(provider.requests) == 1
        await database.execute("UPDATE runs SET tainted=false WHERE id=$1", c.run)
        await feed.remember(c)
        assert len(provider.requests) == 3
        assert provider.requests[-1][0] == f"{root}/sessions/{c.thread.hex}/messages"
        assert "private reply" in json.dumps(provider.requests[-1][1])
        await database.execute("DELETE FROM memberships WHERE user_id=$1", c.user)
        await feed.remember(c)
        assert len(provider.requests) == 3


def test_workspace_identifier_preserves_guid_byte_order() -> None:
    assert workspace(UUID(int=0), UUID(int=0)) == "/v3/workspaces/ad7a686662f877bd6c8fc18b8e9f8e20"
