"""Spaces, people, bots and conversations for the search tests, written as the database's owner."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
from test_message_send_keys import _ready

from drover.data import DatabasePool
from drover.ids import uuid7
from drover.policy import Policy
from drover.threads.search import Search, search
from drover.threads.search_limits import SearchLimiter
from drover.threads.service import Threads

EVERYONE = UUID(int=0)
START = datetime(2026, 11, 1, 12, tzinfo=UTC)


def text(value: str) -> list[dict[str, object]]:
    return [{"type": "text", "text": value}]


@dataclass
class World:
    database: asyncpg.Connection
    pool: DatabasePool
    space: UUID = field(default_factory=uuid7)
    person: UUID = field(default_factory=uuid7)
    bot: UUID = field(default_factory=uuid7)
    positions: int = 0

    @classmethod
    async def create(cls, database: asyncpg.Connection, pool: DatabasePool) -> "World":
        world = cls(database, pool)
        await world.add_space(world.space)
        await world.add_person(world.space, world.person)
        await world.add_bot("Scout", bot=world.bot)
        return world

    @classmethod
    async def signed_in(
        cls, database: asyncpg.Connection, pool: DatabasePool, files: Path
    ) -> tuple[httpx.AsyncClient, "World"]:
        """The first person of a new server, over HTTP, with the rest written beside them."""
        client, account, space, bot, _ = await _ready(database, pool, files)
        return client, cls(database, pool, space, account.user_id, bot)

    async def add_space(self, space: UUID) -> UUID:
        await self.database.execute(
            "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Space',$2)",
            space,
            f"space-{space.hex}",
        )
        return space

    async def add_person(
        self, space: UUID, person: UUID | None = None, role: str = "member"
    ) -> UUID:
        person = person or uuid7()
        name = person.hex
        await self.database.execute(
            """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
                   email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
                   two_factor_enabled,lockout_enabled,access_failed_count)
               VALUES($1,$2::text,upper($2),$3::text,upper($3),true,$2,$2,false,false,false,0)""",
            person,
            name,
            f"{name}@example.test",
        )
        await self.database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
            uuid7(),
            space,
            person,
            role,
        )
        return person

    async def add_bot(
        self, name: str, *, space: UUID | None = None, bot: UUID | None = None
    ) -> UUID:
        bot, space = bot or uuid7(), space or self.space
        connection = uuid7()
        await self.database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
               VALUES($1,$2,'Example','openai_compatible','none','space','ready')""",
            connection,
            space,
        )
        await self.database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,status,depth)
               VALUES($1,$2,$3,$4,'','',$5,'example','none','active',0)""",
            bot,
            space,
            name,
            f"bot-{bot.hex}",
            connection,
        )
        return bot

    async def add_thread(
        self,
        *,
        space: UUID | None = None,
        bot: UUID | None = None,
        owner: UUID | None = None,
        shared: bool = False,
        **columns: Any,
    ) -> UUID:
        thread, owner = uuid7(), owner or self.person
        row = {
            "id": thread,
            "space_id": space or self.space,
            "bot_id": bot or self.bot,
            "owner_user_id": owner,
            "audience_user_id": EVERYONE if shared else owner,
            "origin": "chat",
        } | columns
        await self._insert("threads", row)
        return thread

    async def say(self, thread: UUID, words: str | list[dict[str, object]], **columns: Any) -> UUID:
        """One message, a second after the last, as the person unless a role is given."""
        self.positions += 1
        message = uuid7()
        home = await self.database.fetchrow(
            "SELECT space_id, audience_user_id FROM threads WHERE id=$1", thread
        )
        assert home is not None
        parts = text(words) if isinstance(words, str) else words
        row = {
            "id": message,
            "space_id": home["space_id"],
            "audience_user_id": home["audience_user_id"],
            "thread_id": thread,
            "position": self.positions,
            "role": "user",
            "parts": json.dumps(parts),
            "created_at": START + timedelta(seconds=self.positions),
        } | columns
        await self._insert("messages", row)
        return message

    async def add_project(self, name: str, space: UUID | None = None) -> UUID:
        project = uuid7()
        await self._insert(
            "projects",
            {"id": project, "space_id": space or self.space, "name": name, "instructions": ""},
        )
        return project

    async def add_file(self, project: UUID, name: str, space: UUID | None = None) -> UUID:
        file, space = uuid7(), space or self.space
        # The database itself lets only an owner or admin of the space change a project's files.
        owner = await self.database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1 AND role='owner'", space
        ) or await self.add_person(space, role="owner")
        async with self.database.transaction():
            await self.database.execute(
                """SELECT set_config('drover.space_id',$1,true),
                          set_config('drover.user_id',$2,true)""",
                str(space),
                str(owner),
            )
            await self._insert(
                "files",
                {
                    "id": file,
                    "space_id": space,
                    "audience_user_id": EVERYONE,
                    "storage_key": file.hex,
                    "name": name,
                    "content_type": "text/plain",
                    "size": 12,
                    "sha256": "0" * 64,
                    "created_by_user_id": owner,
                    "project_id": project,
                },
            )
        return file

    async def forget_the_index(self) -> None:
        """The space as an upgrade finds it: messages from before search_entries existed."""
        await self.database.execute("DELETE FROM search_entries")
        await self.database.execute("UPDATE spaces SET search_backfilled_at = NULL")

    async def use_window(self) -> None:
        await self.database.execute("UPDATE spaces SET search_backfilled_at = NULL")

    def threads(self, person: UUID | None = None, space: UUID | None = None) -> Threads:
        return Threads(self.pool, space or self.space, person or self.person)

    async def find(
        self,
        query: str,
        *,
        person: UUID | None = None,
        space: UUID | None = None,
        policy: Policy | None = None,
        **body: Any,
    ) -> dict[str, Any]:
        return await search(
            self.threads(person, space),
            Search.model_validate({"query": query} | body),
            policy or Policy.resolve(),
            SearchLimiter(),
        )

    async def found(self, query: str, **options: Any) -> set[UUID]:
        return {hit["messageId"] for hit in (await self.find(query, **options))["hits"]}

    async def _insert(self, table: str, row: dict[str, Any]) -> None:
        names = ", ".join(row)
        values = ", ".join(f"${place}" for place in range(1, len(row) + 1))
        await self.database.execute(
            f"INSERT INTO {table} ({names}) VALUES ({values})",  # noqa: S608 - fixed identifiers
            *row.values(),
        )
