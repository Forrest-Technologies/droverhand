"""Conversation search at scale: the backfill, the trigger on messages, and indexed search.

It makes its own database beside the one the address names, fills it from a fixed seed, measures,
and drops it. No test run starts it:

    DROVER_TEST_POSTGRES=postgresql://... python -m checks.search_benchmark --messages 100000

One million messages take several GB of disk. The targets are for that size, so a smaller run
says what it measured and not how the full size would do.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.schema import configure_database, migrate
from drover.threads.search import Search, search
from drover.threads.search_backfill import SearchBackfill
from drover.threads.search_limits import SearchLimiter
from drover.threads.service import Threads

FULL_SIZE = 1_000_000
SPACES = 4
_PEOPLE = 5
_THREADS = 200
_NEWEST = datetime(2026, 12, 1, tzinfo=UTC)
_EVERYONE = UUID(int=0)

# What the plan for global search asks of one million messages.
_TARGETS = {
    "backfill messages/s": (5000.0, "at least"),
    "trigger p95 ms": (2.0, "at most"),
    "search p95 ms": (300.0, "at most"),
    "search p99 ms": (800.0, "at most"),
}

# The words of a language do not come up equally often: these are the most common, and each word
# after them is rarer than the one before.
_COMMON = """
the to and of a in is it you that for on with this be are we as have not can from or will if
your was at an do so but they what
""".split()  # noqa: SIM905 - a list of words, one to a line, hides them
_KNOWN = """
plan report server backup invoice garden meeting database customer budget release migration
schedule password contract holiday printer warranty calendar shipment inventory telescope
lighthouse orchestra saxophone glacier porcelain
""".split()  # noqa: SIM905 - a list of words, one to a line, hides them
_VOCABULARY = 20_000

QUERIES = (
    *_KNOWN,
    "server backup",
    "budget report",
    "customer invoice",
    "database migration plan",
    "release schedule or holiday calendar",
    "contract -budget",
    '"server backup"',
    '"garden plan"',
    "migrat",
    "invent",
    "ware",
    "what is the plan for the server",
)


def vocabulary() -> tuple[list[str], list[float]]:
    """Every word with how much of the text has been said once it is reached, as Zipf has it."""
    chance = random.Random(359)  # noqa: S311 - the same words on every run
    syllables = [first + second for first in "bcdfghklmnprstvw" for second in "aeiou"]
    words = list(_COMMON)
    known = iter(_KNOWN)
    # A known word at about rank 40, and each next one a quarter further down.
    due = 40.0
    while len(words) < _VOCABULARY:
        if len(words) >= due and (word := next(known, None)):
            words.append(word)
            due *= 1.25
        else:
            words.append("".join(chance.choices(syllables, k=chance.randint(2, 4))))
    reached = itertools.accumulate(1 / (rank + 2.7) for rank in range(1, len(words) + 1))
    return words, list(reached)


@dataclass(frozen=True, slots=True)
class Row:
    id: UUID
    space: UUID
    audience: UUID
    thread: UUID
    position: int
    role: str
    text: str
    sent: datetime

    def record(self) -> tuple[object, ...]:
        parts = json.dumps([{"type": "text", "text": self.text}])
        return (
            self.id,
            self.space,
            self.audience,
            self.thread,
            self.position,
            self.role,
            parts,
            self.sent,
        )


@dataclass(frozen=True, slots=True)
class Place:
    space: UUID
    bot: UUID
    people: tuple[UUID, ...]
    threads: tuple[tuple[UUID, UUID, UUID], ...]
    """Each thread's id, owner and audience."""


def _ids(chance: random.Random) -> UUID:
    return UUID(int=chance.getrandbits(128), version=4)


def places(count: int = SPACES) -> list[Place]:
    chance = random.Random(703)  # noqa: S311 - the same ids on every run
    made = []
    for _ in range(count):
        people = tuple(_ids(chance) for _ in range(_PEOPLE))
        threads = []
        for number in range(_THREADS):
            owner = people[number % _PEOPLE]
            # Half the conversations are shared with the space.
            threads.append((_ids(chance), owner, _EVERYONE if number % 2 else owner))
        made.append(Place(_ids(chance), _ids(chance), people, tuple(threads)))
    return made


def rows(place: Place, count: int, seed: int) -> Iterator[Row]:
    """A question of about fifteen words, then an answer of about eighty, over one year."""
    chance = random.Random(seed)  # noqa: S311 - the same messages on every run
    words, reached = vocabulary()
    for number in range(count):
        thread, _, audience = place.threads[(number // 2) % len(place.threads)]
        asked = number % 2 == 0
        length = max(1, min(2000, int(chance.lognormvariate(2.5 if asked else 4.1, 0.7))))
        yield Row(
            _ids(chance),
            place.space,
            audience,
            thread,
            number + 1,
            "user" if asked else "assistant",
            " ".join(chance.choices(words, cum_weights=reached, k=length)),
            _NEWEST - timedelta(days=365) * ((count - number) / count),
        )


def percentile(values: Sequence[float], share: float) -> float:
    """The nearest rank: a value that was measured, never one between two."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def verdict(name: str, value: float) -> str:
    target, which = _TARGETS[name]
    met = value >= target if which == "at least" else value <= target
    # Shown rounded away from the target, so no rounding makes a miss look met.
    shown = math.floor(value * 100) / 100 if which == "at least" else math.ceil(value * 100) / 100
    return f"{name}: {shown:,.2f} (target {which} {target:,.0f}): {'met' if met else 'missed'}"


def _spread(name: str, values: Sequence[float]) -> str:
    return f"{name} p50 {percentile(values, 0.5):.2f} ms, longest {max(values):.2f} ms"


@dataclass(slots=True)
class Report:
    messages: int
    measured: int
    values: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    plan: str = ""

    def text(self) -> str:
        lines = [f"{self.messages:,} messages, {self.measured:,} in the searched space"]
        if self.messages < FULL_SIZE:
            lines.append(f"The targets are for {FULL_SIZE:,} messages; this run is smaller.")
        lines += [verdict(name, value) for name, value in self.values.items()]
        return "\n".join([*lines, *self.notes, "", self.plan])


@asynccontextmanager
async def _database(server: str) -> AsyncIterator[str]:
    """A migrated database of its own, dropped whatever happens."""
    name = f"drover_search_bench_{os.getpid()}"
    admin = await asyncpg.connect(server)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        dsn = urlunsplit(urlsplit(server)._replace(path=f"/{name}"))
        try:
            owner = await asyncpg.connect(dsn)
            try:
                await configure_database(owner)
                await owner.execute("SET ROLE drover_owner")
                await migrate(owner)
            finally:
                await owner.close()
            yield dsn
        finally:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


async def _seed(db: asyncpg.Connection, made: Sequence[Place], each: int) -> None:
    """Everything as an upgrade finds it: no trigger ran and no space is indexed."""
    await db.execute("SET session_replication_role = replica")
    for place in made:
        space, bot = place.space, place.bot
        await db.execute(
            """INSERT INTO spaces(id,kind,name,slug,search_backfilled_at)
               VALUES($1,'shared','Bench',$2,NULL)""",
            space,
            space.hex,
        )
        await db.executemany(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$1,'member')",
            [(person, space) for person in place.people],
        )
        await db.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,status,depth)
               VALUES($1,$2,'Bench',$3,'','',$1,'none','none','active',0)""",
            bot,
            space,
            bot.hex,
        )
        await db.executemany(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
               VALUES($1,$2,$3,$4,$5,'chat')""",
            [(thread, space, audience, bot, owner) for thread, owner, audience in place.threads],
        )
    for seed, place in enumerate(made):
        await db.copy_records_to_table(
            "messages",
            columns=(
                "id",
                "space_id",
                "audience_user_id",
                "thread_id",
                "position",
                "role",
                "parts",
                "created_at",
            ),
            records=(row.record() for row in rows(place, each, seed)),
        )
    await db.execute("SET session_replication_role = origin")
    # What autovacuum does on a server that has been running.
    await db.execute("VACUUM ANALYZE messages, threads, spaces, bots")


async def _backfill(db: asyncpg.Connection, pool: DatabasePool, messages: int) -> float:
    started = time.perf_counter()
    await SearchBackfill(pool).sweep()
    took = time.perf_counter() - started
    waiting = await db.fetchval("SELECT count(*) FROM spaces WHERE search_backfilled_at IS NULL")
    indexed = await db.fetchval("SELECT count(*) FROM search_entries")
    if waiting or indexed != messages:
        raise RuntimeError(f"The backfill indexed {indexed} of {messages} messages.")
    await db.execute("VACUUM ANALYZE search_entries")
    return messages / took


async def _trigger(pool: DatabasePool, place: Place, count: int) -> list[float]:
    """Milliseconds the trigger took of each send, as PostgreSQL itself times it."""
    took = []
    for row in rows(place, count, seed=1):
        user = row.audience if row.audience.int else place.people[0]
        async with TenantScope(pool.raw_pool, TenantContext(place.space, user)).begin() as work:
            plan = await work.connection.fetchval(
                """EXPLAIN (ANALYZE, FORMAT JSON) INSERT INTO messages
                   (id,space_id,audience_user_id,thread_id,position,role,parts,created_at)
                   VALUES($1,$2,$3,$4,$5 + 10000000,$6,$7,$8)""",
                *Row(
                    UUID(int=row.id.int ^ 1),
                    row.space,
                    row.audience,
                    row.thread,
                    row.position,
                    row.role,
                    row.text,
                    _NEWEST,
                ).record(),
            )
            await work.commit()
        (fired,) = [
            trigger["Time"]
            for trigger in json.loads(plan)[0]["Triggers"]
            if trigger["Trigger Name"] == "trg_messages_search_entry_insert"
        ]
        took.append(float(fired))
    return took


async def _searches(
    pool: DatabasePool, place: Place, count: int, callers: int
) -> tuple[list[float], int]:
    """Whole searches as the route runs them, with the callers all searching at once."""
    policy = Policy.resolve(
        "self_hosted",
        {
            "MaxConcurrentSearchesPerUser": "No limit",
            "MaxConcurrentSearchesPerSpace": "No limit",
            "MaxConcurrentSearches": "No limit",
            "MaxSearchSeconds": "No limit",
        },
    )
    limiter = SearchLimiter()
    waiting = iter(enumerate(itertools.islice(itertools.cycle(QUERIES), count)))
    took = []
    hits = 0

    async def caller() -> None:
        nonlocal hits
        for number, query in waiting:
            threads = Threads(pool, place.space, place.people[number % _PEOPLE])
            asked = Search.model_validate({"query": query})
            started = time.perf_counter()
            found: dict[str, Any] = await search(threads, asked, policy, limiter)
            took.append((time.perf_counter() - started) * 1000)
            if not found["indexed"]:
                raise RuntimeError("A search did not use the index.")
            hits += len(found["hits"])

    await asyncio.gather(*(caller() for _ in range(callers)))
    return took, hits


async def _plan(db: asyncpg.Connection, place: Place, query: str) -> str:
    """EXPLAIN (ANALYZE, BUFFERS) of the search function's own query, as it ran."""
    reported: list[str] = []
    db.add_log_listener(lambda _connection, log: reported.append(log.message))
    await db.execute("LOAD 'auto_explain'")
    async with db.transaction():
        for setting, value in (
            ("auto_explain.log_min_duration", "0"),
            ("auto_explain.log_nested_statements", "on"),
            ("auto_explain.log_analyze", "on"),
            ("auto_explain.log_buffers", "on"),
            ("auto_explain.log_level", "notice"),
            ("drover.space_id", str(place.space)),
            ("drover.user_id", str(place.people[0])),
        ):
            await db.execute("SELECT set_config($1,$2,true)", setting, value)
        await db.fetch(
            """SELECT * FROM sys.search_entry_ids(websearch_to_tsquery('english', $1),
               false,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,31)""",
            query,
        )
    (plan,) = [message for message in reported if "Scan on search_entries" in message]
    # What comes before the plan is the query's own text.
    lines = plan.splitlines()
    return "\n".join(lines[next(n for n, line in enumerate(lines) if "(cost=" in line) :])


async def measure(server: str, messages: int, queries: int, callers: int) -> Report:
    each = messages // SPACES
    made = places()
    report = Report(each * SPACES, each)
    async with _database(server) as dsn:
        db = await asyncpg.connect(dsn)
        pool = await DatabasePool.open(f"{dsn}?role=drover_app", max_size=callers)
        try:
            await _seed(db, made, each)
            report.values["backfill messages/s"] = await _backfill(db, pool, report.messages)
            sent = await _trigger(pool, made[0], 1000)
            report.values["trigger p95 ms"] = percentile(sent, 0.95)
            await _searches(pool, made[0], len(QUERIES), callers)
            took, hits = await _searches(pool, made[0], queries, callers)
            report.values["search p95 ms"] = percentile(took, 0.95)
            report.values["search p99 ms"] = percentile(took, 0.99)
            (sizes,) = await db.fetch(
                """SELECT pg_size_pretty(pg_total_relation_size('messages')) AS messages,
                          pg_size_pretty(pg_table_size('search_entries')) AS entries,
                          pg_size_pretty(pg_indexes_size('search_entries')) AS indexes,
                          current_setting('server_version') AS version"""
            )
            report.notes = [
                _spread("trigger", sent) + f" of {len(sent)} sends",
                _spread("search", took) + f" of {len(took)} by {callers} callers, {hits} hits",
                f"PostgreSQL {sizes['version']}: messages {sizes['messages']}, "
                + f"search_entries {sizes['entries']}, its indexes {sizes['indexes']}",
            ]
            report.plan = await _plan(db, made[0], "migration")
        finally:
            await pool.close()
            await db.close()
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure conversation search at scale.")
    parser.add_argument("--messages", type=int, default=FULL_SIZE)
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--callers", type=int, default=20)
    args = parser.parse_args(argv)
    server = os.environ.get("DROVER_TEST_POSTGRES", "")
    if not server.startswith(("postgres://", "postgresql://")):
        parser.error("DROVER_TEST_POSTGRES must be the postgresql:// address of a test server.")
    if args.messages < SPACES * _THREADS or args.queries < 1 or args.callers < 1:
        parser.error(f"Give at least {SPACES * _THREADS} messages, one query and one caller.")
    print(asyncio.run(measure(server, args.messages, args.queries, args.callers)).text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
