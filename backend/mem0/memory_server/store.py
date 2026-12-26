"""The two tables, and every statement that touches them.

``turns`` holds what was said until its facts are taken out, then only its key, so a turn sent twice
is stored once. ``facts`` holds what Mem0 took out. Both carry the person, the bot and the
conversation on every row, and no text is kept anywhere else.
"""

import hashlib
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Self

import asyncpg

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS facts (
    id uuid PRIMARY KEY,
    user_id text NOT NULL,
    agent_id text NOT NULL,
    run_id text NOT NULL,
    text text NOT NULL,
    hash text NOT NULL,
    learned_at timestamptz NOT NULL,
    model text NOT NULL,
    vector vector NOT NULL,
    UNIQUE (user_id, run_id, hash)
);
CREATE INDEX IF NOT EXISTS facts_model ON facts (model);
CREATE TABLE IF NOT EXISTS turns (
    id text PRIMARY KEY,
    user_id text NOT NULL,
    agent_id text NOT NULL,
    run_id text NOT NULL,
    messages jsonb,
    said_at timestamptz NOT NULL,
    position bigint GENERATED ALWAYS AS IDENTITY,
    received_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS turns_conversation ON turns (user_id, run_id);
CREATE INDEX IF NOT EXISTS turns_waiting ON turns (position) WHERE messages IS NOT NULL;
"""
# One start at a time creates the tables.
_SCHEMA_LOCK: Final = 720_099
# How long after each failure a turn is tried again. After the last one its words are dropped.
_RETRY_SECONDS: Final = (30, 120, 600, 3_600, 21_600, 21_600, 21_600, 21_600)


@dataclass(frozen=True, slots=True)
class Scope:
    user: str
    agent: str
    run: str


@dataclass(frozen=True, slots=True)
class Turn:
    id: str
    scope: Scope
    messages: list[dict[str, str]]
    said_at: datetime
    attempts: int


@dataclass(frozen=True, slots=True)
class Fact:
    id: str
    text: str
    hash: str
    learned_at: datetime
    vector: list[float]


@dataclass(frozen=True, slots=True)
class Found:
    id: str
    text: str
    hash: str
    learned_at: datetime
    score: float


def key(scope: Scope, messages: Sequence[dict[str, str]]) -> str:
    """The same for the same words, said at the same time in the same conversation."""
    told = json.dumps([scope.user, scope.agent, scope.run, list(messages)], sort_keys=True)
    return hashlib.sha256(told.encode()).hexdigest()


def _numbers(vector: Sequence[float]) -> str:
    return "[" + ",".join(map(repr, vector)) + "]"


def _found(row: Any) -> Found:
    return Found(str(row["id"]), row["text"], row["hash"], row["learned_at"], float(row["score"]))


@dataclass(frozen=True, slots=True)
class Store:
    pool: Any

    @classmethod
    @asynccontextmanager
    async def open(
        cls, *, host: str, port: int, database: str, user: str, password: str, size: int = 5
    ) -> AsyncIterator[Self]:
        pool = await asyncpg.create_pool(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            min_size=1,
            max_size=size,
            timeout=5,
            command_timeout=20,
        )
        try:
            async with pool.acquire() as db, db.transaction():
                await db.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK)
                await db.execute(_SCHEMA)
            yield cls(pool)
        finally:
            await pool.close()

    async def ready(self) -> None:
        await self.pool.fetchval("SELECT 1", timeout=3)

    async def accept(
        self, scope: Scope, messages: Sequence[dict[str, str]], said_at: datetime
    ) -> None:
        await self.pool.execute(
            """INSERT INTO turns(id,user_id,agent_id,run_id,messages,said_at)
               VALUES($1,$2,$3,$4,$5::jsonb,$6) ON CONFLICT (id) DO NOTHING""",
            key(scope, messages),
            scope.user,
            scope.agent,
            scope.run,
            json.dumps(list(messages)),
            said_at,
        )

    async def take(self) -> Turn | None:
        """The oldest due turn, leased for longer than any piece of work takes. Turns of one
        conversation are read in order, except that one which keeps failing holds up no others."""
        row = await self.pool.fetchrow(
            """UPDATE turns SET due_at=now()+interval '15 minutes',attempts=attempts+1
                WHERE id=(SELECT t.id FROM turns t
                   WHERE t.messages IS NOT NULL AND t.due_at<=now()
                     AND NOT EXISTS(SELECT FROM turns b WHERE b.user_id=t.user_id
                       AND b.run_id=t.run_id AND b.messages IS NOT NULL
                       AND b.position<t.position AND b.attempts<3)
                   ORDER BY t.position LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id,user_id,agent_id,run_id,messages,said_at,attempts"""
        )
        if row is None:
            return None
        return Turn(
            row["id"],
            Scope(row["user_id"], row["agent_id"], row["run_id"]),
            json.loads(row["messages"]),
            row["said_at"],
            row["attempts"],
        )

    async def finish(self, turn: Turn, model: str, facts: Sequence[Fact]) -> bool:
        """Keep the facts and drop the words, together. A turn that was forgotten while its facts
        were taken out is gone, and then nothing is kept."""
        async with self.pool.acquire() as db, db.transaction():
            kept = await db.fetchval(
                """UPDATE turns SET messages=NULL,received_at=now()
                    WHERE id=$1 AND messages IS NOT NULL RETURNING true""",
                turn.id,
            )
            if not kept:
                return False
            await db.executemany(
                """INSERT INTO facts(id,user_id,agent_id,run_id,text,hash,learned_at,model,vector)
                   VALUES($1::text::uuid,$2,$3,$4,$5,$6,$7,$8,$9::text::vector)
                   ON CONFLICT (user_id,run_id,hash) DO NOTHING""",
                [
                    (
                        fact.id,
                        turn.scope.user,
                        turn.scope.agent,
                        turn.scope.run,
                        fact.text,
                        fact.hash,
                        fact.learned_at,
                        model,
                        _numbers(fact.vector),
                    )
                    for fact in facts
                ],
            )
        return True

    async def wait(self, turn: Turn, seconds: int) -> None:
        """No model could read it. That is not the turn's failure, so it does not count."""
        await self.pool.execute(
            """UPDATE turns SET due_at=now()+make_interval(secs=>$2),attempts=$3
                WHERE id=$1 AND messages IS NOT NULL""",
            turn.id,
            float(seconds),
            turn.attempts - 1,
        )

    async def fail(self, turn: Turn) -> None:
        """Try again later, and drop the words after the last try."""
        if turn.attempts > len(_RETRY_SECONDS):
            await self.pool.execute("UPDATE turns SET messages=NULL WHERE id=$1", turn.id)
            return
        await self.pool.execute(
            "UPDATE turns SET due_at=now()+make_interval(secs=>$2) WHERE id=$1",
            turn.id,
            float(_RETRY_SECONDS[turn.attempts - 1]),
        )

    async def tidy(self) -> None:
        """Words wait at most this long for a model, and a key is known this long after."""
        await self.pool.execute("DELETE FROM turns WHERE received_at<now()-interval '7 days'")

    async def forget(self, user: str, run: str | None) -> None:
        """One conversation, or everything about the person. The turns go first: ``finish`` holds
        its turn until its facts are kept, so the second statement sees them."""
        async with self.pool.acquire() as db, db.transaction():
            await db.execute(
                "DELETE FROM turns WHERE user_id=$1 AND ($2::text IS NULL OR run_id=$2)", user, run
            )
            await db.execute(
                "DELETE FROM facts WHERE user_id=$1 AND ($2::text IS NULL OR run_id=$2)", user, run
            )

    async def nearest(
        self,
        user: str,
        agents: Sequence[str],
        runs: Sequence[str],
        model: str,
        vector: Sequence[float],
        limit: int,
    ) -> list[Found]:
        rows = await self.pool.fetch(
            """SELECT id,text,hash,learned_at,greatest(0,1-(vector<=>$5::text::vector)) AS score
                 FROM facts WHERE user_id=$1 AND agent_id=ANY($2::text[]) AND run_id=ANY($3::text[])
                  AND model=$4 ORDER BY score DESC,learned_at DESC LIMIT $6""",
            user,
            list(agents),
            list(runs),
            model,
            _numbers(vector),
            limit,
        )
        return [_found(row) for row in rows]

    async def newest(
        self, user: str, agents: Sequence[str], runs: Sequence[str], limit: int
    ) -> list[Found]:
        rows = await self.pool.fetch(
            """SELECT id,text,hash,learned_at,0 AS score FROM facts
                WHERE user_id=$1 AND agent_id=ANY($2::text[]) AND run_id=ANY($3::text[])
                ORDER BY learned_at DESC,id LIMIT $4""",
            user,
            list(agents),
            list(runs),
            limit,
        )
        return [_found(row) for row in rows]

    async def outdated(self, model: str, limit: int) -> list[tuple[str, str]]:
        """Facts whose vectors another model made."""
        rows = await self.pool.fetch(
            "SELECT id,text FROM facts WHERE model<>$1 LIMIT $2", model, limit
        )
        return [(str(row["id"]), row["text"]) for row in rows]

    async def renew(self, model: str, vectors: Sequence[tuple[str, Sequence[float]]]) -> None:
        await self.pool.executemany(
            "UPDATE facts SET model=$2,vector=$3::text::vector WHERE id=$1::text::uuid",
            [(identity, model, _numbers(vector)) for identity, vector in vectors],
        )
