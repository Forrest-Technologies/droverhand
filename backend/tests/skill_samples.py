"""A signed-in owner and member of one space, with a bot, for the tests of skills."""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.vault import Vault


async def add_bot(database: asyncpg.Connection, space: UUID, user: UUID, name: str) -> UUID:
    model, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,$3,'openai','none','space','ready')""",
        model,
        space,
        f"Model {bot}",
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,
                created_by_user_id)
           VALUES($1,$2,$3,$4,'','',$5,'model','private','{}','active',0,$6)""",
        bot,
        space,
        name,
        f"bot-{bot.hex[:8]}",
        model,
        user,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,ancestor_bot_id,descendant_bot_id,distance)
           VALUES($1,$2,$2,0)""",
        space,
        bot,
    )
    return bot


@dataclass
class Studio:
    owner: httpx.AsyncClient
    member: httpx.AsyncClient
    user: UUID
    space: UUID
    bot: UUID
    path: str

    async def skill(self, name: str = "export-report", **values: str) -> dict[str, Any]:
        body = {"name": name, "description": f"When {name} is asked.", "steps": "1. Do it."}
        reply = await self.owner.post(self.path + "/skills", json=body | values)
        assert reply.status_code == 201, reply.text
        made: dict[str, Any] = reply.json()
        return made

    async def switch(self, bot: UUID, skill: dict[str, Any], *, on: bool = True) -> httpx.Response:
        return await self.owner.request(
            "PUT" if on else "DELETE", f"{self.path}/bots/{bot}/skills/{skill['id']}"
        )


@asynccontextmanager
async def studio(
    database: asyncpg.Connection, app_pool: DatabasePool, policy: Policy = DEFAULT
) -> AsyncIterator[Studio]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(f"{uuid4()}@example.test", "A", secrets.token_urlsafe(24))
    member = await accounts._create(
        f"{uuid4()}@example.test", "B", secrets.token_urlsafe(24), first=False, terms=None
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
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]), policy=policy)

    def client(identity: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Authorization": "Bearer " + tickets.issue("access", identity)},
        )

    bot = await add_bot(database, space, owner.user_id, "Scout")
    async with client(owner) as first, client(member) as second:
        yield Studio(first, second, owner.user_id, space, bot, f"/api/spaces/{space}")
