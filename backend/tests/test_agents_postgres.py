"""PostgreSQL proofs for canonical history and opaque framework sessions."""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from uuid import UUID, uuid4

import asyncpg

from drover.accounts.credentials import hash_password
from drover.agents import (
    CanonicalMessage,
    PostgresCanonicalHistory,
    PostgresSessionStore,
    SessionKey,
    TextPart,
    ToolCallPart,
    ToolResultPart,
)
from drover.data import DatabasePool


@dataclass(frozen=True, slots=True)
class _World:
    user: UUID
    other_user: UUID
    space: UUID
    bot: UUID
    thread: UUID
    run: UUID

    @property
    def key(self) -> SessionKey:
        return SessionKey(
            str(self.space),
            str(self.user),
            str(self.thread),
            str(self.bot),
        )


async def _seed(database: asyncpg.Connection[asyncpg.Record]) -> _World:
    world = _World(*(uuid4() for _ in range(6)))
    for user in (world.user, world.other_user):
        email = f"{user}@example.test"
        await database.execute(
            """INSERT INTO users
               (id,email,normalized_email,user_name,normalized_user_name,password_hash,
                security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
                lockout_enabled,access_failed_count)
               VALUES($1,$2,$3,$2,$3,$4,$5,false,false,false,true,0)""",
            user,
            email,
            email.upper(),
            hash_password(secrets.token_urlsafe(20)),
            secrets.token_hex(16),
        )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Sample',$2)",
        world.space,
        f"sample-{world.space.hex}",
    )
    connection = uuid4()
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Scripted','openai_compatible','none','space','ready')""",
        connection,
        world.space,
    )
    await database.execute(
        """INSERT INTO bots
           (id,space_id,name,handle,description_for_bots,instructions,
            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Bot','bot','','',$3,'scripted','none','active',0,$4)""",
        world.bot,
        world.space,
        connection,
        world.user,
    )
    await database.execute(
        """INSERT INTO threads
           (id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        world.thread,
        world.space,
        world.user,
        world.bot,
    )
    await database.execute(
        """INSERT INTO runs
           (id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
            depth,status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0)""",
        world.run,
        world.space,
        world.thread,
        world.bot,
        world.user,
    )
    await database.execute(
        """INSERT INTO messages
           (id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
        uuid4(),
        world.space,
        world.user,
        world.thread,
        json.dumps([{"type": "text", "text": "Hello"}]),
    )
    return world


async def test_postgres_session_round_trip_and_audience_isolation(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    store = PostgresSessionStore(app_pool)
    state: dict[str, object] = {
        "type": "session",
        "session_id": "session-1",
        "state": {"pending": [{"id": "approval-1"}]},
    }

    await store.save(world.key, state)

    assert await store.load(world.key) == state
    assert (
        await database.fetchval(
            "SELECT framework_version FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2",
            world.thread,
            world.bot,
        )
        == "python:1.29.0"
    )
    other = SessionKey(
        str(world.space),
        str(world.other_user),
        str(world.thread),
        str(world.bot),
    )
    assert await store.load(other) is None

    await database.execute(
        """UPDATE agent_sessions
              SET state=$3::json,framework_version=$4
            WHERE thread_id=$1 AND bot_id=$2""",
        world.thread,
        world.bot,
        json.dumps({"legacy": True}),
        "1.29.0",
    )

    assert await store.load(world.key) is None
    preserved = await database.fetchrow(
        """SELECT state::text AS state,framework_version
             FROM agent_sessions
            WHERE thread_id=$1 AND bot_id=$2""",
        world.thread,
        world.bot,
    )
    assert preserved is not None
    assert json.loads(preserved["state"]) == {"legacy": True}
    assert preserved["framework_version"] == "1.29.0"


async def test_postgres_canonical_history_uses_existing_message_schema(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    history = PostgresCanonicalHistory(app_pool, world.key, str(world.run))

    assert (await history.load())[0].parts == [TextPart("Hello")]
    await history.append(
        [
            CanonicalMessage(
                "assistant",
                [
                    ToolCallPart("call-1", "lookup", {"query": "answer"}),
                ],
            ),
            CanonicalMessage(
                "tool",
                [ToolResultPart("call-1", {"answer": 42}, False)],
            ),
            CanonicalMessage("assistant", [TextPart("It is 42.")]),
        ]
    )

    messages = await history.load()
    assert [message.role for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert messages[-1].parts == [TextPart("It is 42.")]
    rows = await database.fetch(
        "SELECT role,parts FROM messages WHERE thread_id=$1 ORDER BY position",
        world.thread,
    )
    assert json.loads(rows[1]["parts"])[0]["type"] == "tool_call"
    assert json.loads(rows[2]["parts"])[0]["type"] == "tool_result"

    await database.execute(
        "UPDATE threads SET context_from_position=2 WHERE id=$1",
        world.thread,
    )

    context = await history.load()
    assert [message.role for message in context] == ["tool", "assistant"]
