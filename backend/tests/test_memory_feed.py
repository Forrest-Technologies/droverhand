"""Use real tenant roles and a recording transport with no network access."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_image_tool import _seed

from drover.data import DatabasePool
from drover.memory.honcho import Honcho, workspace
from drover.memory.provider import MemoryRefused
from drover.providers.transport import SecureTransport
from drover.worker import feed as feeds
from drover.worker.feed import MemoryFeed, spoken, still_known
from drover.worker.ledger import Claim


@dataclass(frozen=True, slots=True)
class Recording(Honcho):
    requests: list[tuple[str, Any]] = field(default_factory=list)
    failures: list[Exception] = field(default_factory=list)

    async def send(
        self, path: str, body: object | None = None, *, missing_ok: bool = False
    ) -> object:
        self.requests.append((path, json.loads(json.dumps(body))))
        if self.failures:
            raise self.failures.pop()
        return {"representation": "Likes peaches."}


@asynccontextmanager
async def _feed(
    database: asyncpg.Connection, pool: DatabasePool, bot: UUID
) -> AsyncIterator[tuple[MemoryFeed, Recording]]:
    await database.execute(
        """UPDATE bots SET memory_settings='{"enabled":true}' WHERE id=$1""", bot
    )
    async with SecureTransport("https://example.invalid", allow_private_network=False) as transport:
        provider = Recording(transport)
        yield MemoryFeed(pool, provider), provider


async def _facts(feed: MemoryFeed, c: Claim) -> str | None:
    facts, reason = await feed.recall_or_reason(c)
    assert reason is None
    return facts.text if facts else None


async def _say(database: asyncpg.Connection, c: Claim, position: int, *parts: object) -> UUID:
    message = uuid4()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_user_id,parts) VALUES($1,$2,$3,$4,$5,'user',$3,$6::jsonb)""",
        message,
        c.space,
        c.user,
        c.thread,
        position,
        json.dumps(parts),
    )
    return message


async def test_private_memory_is_scoped_and_the_reply_to_recalled_facts_is_remembered(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, reply, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, provider):
        await database.execute("UPDATE bots SET memory_settings='{}' WHERE id=$1", c.bot)
        assert await _facts(feed, c) is None
        assert not provider.requests
        await database.execute(
            """UPDATE bots SET memory_settings='{"enabled":true}' WHERE id=$1""", c.bot
        )
        assert '- "Likes peaches."' in (await _facts(feed, c) or "")
        # Given facts are quoted reference material. They change nothing about the run, so its
        # reply is remembered as any other is.
        assert not await database.fetchval("SELECT tainted FROM runs WHERE id=$1", c.run)
        root = workspace(c.space, c.user)
        assert provider.requests[0][0] == f"{root}/peers/{c.bot.hex}/representation"
        assert provider.requests[0][1]["filters"] == {"session_id": [c.thread.hex]}
        await database.execute(
            """UPDATE runs SET status='completed',finished_at=now(),lease_owner=NULL,
                    lease_expires_at=NULL,tainted=true WHERE id=$1""",
            c.run,
        )
        await database.execute(
            """UPDATE messages SET parts='[{"type":"text","text":"private reply"}]' WHERE id=$1""",
            reply,
        )
        # What a run that read untrusted content said is not remembered.
        await feed.remember(c)
        assert len(provider.requests) == 1
        await database.execute("UPDATE runs SET tainted=false WHERE id=$1", c.run)
        await feed.remember(c)
        assert [path for path, _ in provider.requests[1:]] == [
            f"{root}/sessions",
            f"{root}/sessions/{c.thread.hex}/messages",
        ]
        assert "private reply" in json.dumps(provider.requests[-1][1])
        await database.execute("DELETE FROM memberships WHERE user_id=$1", c.user)
        await feed.remember(c)
        assert len(provider.requests) == 3


async def test_a_routines_reply_is_remembered_when_its_report_is_in_another_conversation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, reply, _ = await _seed(database)
    await database.execute(
        """UPDATE messages SET parts='[{"type":"text","text":"private reply"}]' WHERE id=$1""",
        reply,
    )
    await database.execute(
        """WITH main AS (INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
             SELECT gen_random_uuid(),space_id,audience_user_id,bot_id,owner_user_id,origin
             FROM threads WHERE id=$1 RETURNING id)
           INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,
             run_id,parts)
           SELECT gen_random_uuid(),m.space_id,m.audience_user_id,main.id,900,'assistant',
             m.author_bot_id,$3,m.parts FROM messages m,main WHERE m.id=$2""",
        c.thread,
        reply,
        c.run,
    )
    await database.execute(
        """UPDATE runs SET status='completed',finished_at=now(),lease_owner=NULL,
             lease_expires_at=NULL WHERE id=$1""",
        c.run,
    )
    async with _feed(database, app_pool, c.bot) as (feed, provider):
        await feed.remember(c)
        assert "private reply" in json.dumps(provider.requests[-1][1])


async def test_facts_are_looked_up_with_what_the_person_last_said(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, provider):
        await _say(
            database,
            c,
            2,
            {"type": "bot_mention", "bot_id": str(c.bot), "bot_name": "Painter"},
            {"type": "text", "text": "What should I bake?"},
            # A skill is named as the person named it. Its steps are not theirs to be remembered by.
            {"type": "skill_reference", "name": "baking", "document": "Sift the flour."},
        )
        # A picture on its own says nothing to look up, so the words before it are used.
        await _say(database, c, 3, {"type": "image", "file_id": str(uuid4()), "name": "pie.png"})
        await _facts(feed, c)
        assert provider.requests[-1][1]["search_query"] == (
            "@Painter\nWhat should I bake?\n@baking"
        )
    assert spoken('[{"type":"text","text":null},{"type":"tool_call"}]') == ""


async def test_facts_are_not_given_once_a_conversation_behind_them_is_gone(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    other = await database.fetchval(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
               last_activity_at)
           SELECT gen_random_uuid(),space_id,audience_user_id,bot_id,owner_user_id,origin,now()
           FROM threads WHERE id=$1 RETURNING id""",
        c.thread,
    )
    async with _feed(database, app_pool, c.bot) as (feed, _):
        facts, _ = await feed.recall_or_reason(c)
        assert facts is not None and set(facts.sources) == {c.thread, other}

        async def known() -> bool:
            assert facts is not None
            async with c.begin(app_pool) as work:
                return await still_known(work, c, facts)

        assert await known()
        await database.execute("DELETE FROM threads WHERE id=$1", other)
        assert not await known()
        facts, _ = await feed.recall_or_reason(c)
        assert await known()
        await database.execute("UPDATE bots SET memory_settings='{}' WHERE id=$1", c.bot)
        assert not await known()


async def test_a_planning_pass_is_given_facts_only_when_it_may_read_the_conversations(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    chat = await database.fetchval(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
               last_activity_at)
           SELECT gen_random_uuid(),space_id,audience_user_id,bot_id,owner_user_id,origin,now()
           FROM threads WHERE id=$1 RETURNING id""",
        c.thread,
    )
    await database.execute("UPDATE threads SET origin='initiative' WHERE id=$1", c.thread)
    await database.execute("UPDATE runs SET trigger='initiative' WHERE id=$1", c.run)
    await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", c.bot)
    await database.execute(
        """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,sources)
           VALUES($1,$2,$3,'suggest','["notes"]')""",
        c.space,
        c.bot,
        c.user,
    )
    async with _feed(database, app_pool, c.bot) as (feed, provider):
        assert await _facts(feed, c) is None
        assert not provider.requests
        await database.execute(
            """UPDATE person_initiative SET sources='["conversations"]' WHERE lead_bot_id=$1""",
            c.bot,
        )
        assert await _facts(feed, c) is not None
        # Facts come from the person's conversations and never from the bot's own passes.
        assert provider.requests[0][1]["filters"] == {"session_id": [chat.hex]}


async def test_a_service_that_does_not_answer_is_left_alone_for_a_while(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, provider):
        for failure, reason in ((TimeoutError(), "timeout"), (MemoryRefused(503), "unreachable")):
            provider.requests.clear()
            provider.failures.append(failure)
            assert await feed.recall_or_reason(c) == (None, reason)
            assert await feed.recall_or_reason(c) == (None, reason)
            assert len(provider.requests) == 1
            monkeypatch.setattr(feed, "_resting", (0.0, reason))
            assert await _facts(feed, c)
        # A refusal is an answer, and the next run may be given a different one.
        provider.requests.clear()
        provider.failures.append(MemoryRefused(429))
        assert await feed.recall_or_reason(c) == (None, "retry_later")
        assert await _facts(feed, c)
        assert len(provider.requests) == 2
    assert feeds._REST_SECONDS <= 60


def test_workspace_identifier_preserves_guid_byte_order() -> None:
    assert workspace(UUID(int=0), UUID(int=0)) == "/v3/workspaces/ad7a686662f877bd6c8fc18b8e9f8e20"
