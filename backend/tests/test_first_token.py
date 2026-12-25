"""What a run does between being claimed and showing its first words.

A scripted provider on the loopback answers one call. Every statement the worker sends on the way
is a round trip the person waits for, so they are counted.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

import asyncpg
from aiohttp import web
from isolation_harness import server_dsn
from test_run_stream import Seed, queue_run, seed_runs

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.options import RunOptions
from drover.worker.runtime import Runtime

# Each is a round trip. Transactions count two: how they begin, with their tenant, and how they end.
STATEMENTS = 61


@dataclass(slots=True)
class Provider:
    """An OpenAI-compatible endpoint that says ``words``, one piece each, when it is let."""

    words: tuple[str, ...] = ("Hello", " there")
    origin: str = ""
    # What each request came with, and the connection it came on.
    requests: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    connections: set[int] = field(default_factory=set)
    bodies: list[str] = field(default_factory=list)
    asked: Callable[[], None] = lambda: None
    between: Callable[[], Awaitable[None]] | None = None

    async def answer(self, request: web.Request) -> web.StreamResponse:
        self.bodies.append(await request.text())
        self.asked()
        port = cast("Any", request.transport).get_extra_info("peername")[1]
        self.connections.add(port)
        self.requests.append((port, dict(request.headers)))
        response = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Set-Cookie": f"seen={secrets.token_hex(4)}",
            }
        )
        await response.prepare(request)
        for index, word in enumerate(self.words):
            if index and self.between is not None:
                await self.between()
            piece = {"choices": [{"delta": {"content": word}, "finish_reason": None}]}
            await response.write(f"data: {json.dumps(piece)}\n\n".encode())
        end = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
        await response.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())
        await response.write_eof()
        return response


@asynccontextmanager
async def provider(**settings: Any) -> AsyncIterator[Provider]:
    found = Provider(**settings)
    app = web.Application()
    app.router.add_post("/v1/chat/completions", found.answer)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = cast("Any", site._server).sockets[0].getsockname()[1]
    found.origin = f"http://127.0.0.1:{port}/v1"
    try:
        yield found
    finally:
        await runner.cleanup()


async def answered_by(
    database: asyncpg.Connection,
    pool: DatabasePool,
    seed: Seed,
    vault: Vault,
    origin: str,
    key: str,
) -> None:
    """The seed's bot answers with the model at ``origin``, called with ``key``."""
    scope = TenantScope(pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        secret = await vault.store(work, seed.space, seed.user, "model_key", key)
        await work.commit()
    await database.execute(
        """UPDATE model_connections SET kind='openai_compatible',auth_kind='api_key',
           base_url=$2,secret_id=$3 WHERE space_id=$1""",
        seed.space,
        origin,
        secret,
    )


async def ask(database: asyncpg.Connection, seed: Seed, text: str = "Hi") -> UUID:
    """A queued run that a person's message started."""
    run = await queue_run(database, seed)
    thread = await database.fetchval("SELECT thread_id FROM runs WHERE id=$1", run)
    message = uuid7()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
        message,
        seed.space,
        seed.user,
        thread,
        json.dumps([{"type": "text", "text": text}]),
    )
    await database.execute("UPDATE runs SET trigger_message_id=$2 WHERE id=$1", run, message)
    return run


async def ask_again(
    database: asyncpg.Connection, seed: Seed, earlier: UUID, text: str = "And now?"
) -> UUID:
    """A queued run for the next message of the conversation ``earlier`` ran in."""
    run, message = uuid7(), uuid7()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           SELECT $2,$3,$4,r.thread_id,
                  (SELECT max(position)+1 FROM messages m WHERE m.thread_id=r.thread_id),
                  'user',$4,$5::jsonb
             FROM runs r WHERE r.id=$1""",
        earlier,
        message,
        seed.space,
        seed.user,
        json.dumps([{"type": "text", "text": text}]),
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
               status,tainted,attempt,last_event_seq,trigger_message_id)
           SELECT $2,space_id,thread_id,bot_id,principal_user_id,'message',$2,0,'queued',false,0,0,$3
             FROM runs WHERE id=$1""",
        earlier,
        run,
        message,
    )
    return run


@asynccontextmanager
async def worker_pool(
    database: asyncpg.Connection, sent: list[asyncpg.connection.LoggedQuery], size: int = 4
) -> AsyncIterator[DatabasePool]:
    """The pool a worker opens, as the role it has, with every statement logged as it ends."""
    dsn = server_dsn(str(await database.fetchval("SELECT current_database()")))
    pool = await DatabasePool.open(
        f"{dsn}{'&' if '?' in dsn else '?'}role=drover_app", min_size=size, max_size=size
    )
    try:
        held = [await pool.raw_pool.acquire() for _ in range(size)]
        for connection in held:
            assert await connection.fetchval("SELECT current_user") == "drover_app"
            connection.add_query_logger(sent.append)
        for connection in held:
            await pool.raw_pool.release(connection)
        yield pool
    finally:
        await pool.close()


def until_first_words(sent: list[asyncpg.connection.LoggedQuery]) -> list[str]:
    """The statements from the claim to the one that wrote the run's first words, in order."""
    statements = [entry.query for entry in sent]
    start = next(i for i, query in enumerate(statements) if "sys.claim_runs" in query)
    end = next(i for i, entry in enumerate(sent) if "message.delta" in (entry.args or ()))
    return statements[start : end + 1]


async def test_statements_from_the_claim_to_the_first_words(database: asyncpg.Connection) -> None:
    seed = await seed_runs(database, 0)
    vault = Vault([secrets.token_bytes(32)])
    sent: list[asyncpg.connection.LoggedQuery] = []
    async with provider() as model, worker_pool(database, sent) as pool:
        await answered_by(database, pool, seed, vault, model.origin, secrets.token_urlsafe(16))
        for _ in range(2):  # The first also prepares each statement on its connection.
            runtime = Runtime(pool, vault)
            # A rule suggestion is looked for beside the run, which does not wait for it.
            runtime.suggestions.screen_later = lambda *_: None  # type: ignore[method-assign]
            # So is the run's lease, once a second: how often depends on how fast this machine is.
            options = RunOptions(watch_interval=3600)
            await ask(database, seed)
            sent.clear()
            assert await Runner(pool, runtime.execute, options=options).run_one()
    found = until_first_words(sent)
    assert len(found) == STATEMENTS, "\n---\n".join(query[:160] for query in found)
    # The step's start and its first words share a transaction.
    assert "last_event_seq" in found[-1] and "last_event_seq" in found[-2]
