"""An answer that comes late reaches nobody but the conversation that asked.

An endpoint may send an answer nobody asked for on a connection that lies idle. The next request on
that connection reads it as its own, and so does every one after it. A connection is therefore used
again only for the space, thread, bot, person, model connection and kind of call it was opened for.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_first_token import answered_by, ask, ask_again, worker_pool
from test_run_stream import Seed, seed_runs

from drover.providers import OutboundConnections, resilience
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


@pytest.fixture(autouse=True)
def _own_breakers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resilience, "_BREAKERS", {})


@dataclass(slots=True)
class LateEndpoint:
    """Answers each request with the question it was asked, and once more when it is told to."""

    origin: str = ""
    accepted: int = 0
    _idle: list[tuple[asyncio.StreamWriter, bytes]] = field(default_factory=list)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.accepted += 1
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).lower()
                length = int(head.split(b"content-length:")[1].split(b"\r\n")[0])
                asked = json.loads(await reader.readexactly(length))["messages"][-1]["content"]
                writer.write(_answer(f"Answer to {asked}"))
                await writer.drain()
                self._idle.append((writer, _answer(f"Late answer to {asked}")))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def say_it_again(self) -> None:
        """Send an extra answer on every connection that has carried one."""
        for writer, late in self._idle:
            if not writer.is_closing():
                writer.write(late)
                await writer.drain()
        self._idle.clear()
        await asyncio.sleep(0.2)  # The worker's end takes it in while nobody asks.


def _answer(text: str) -> bytes:
    piece = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    body = f"data: {json.dumps(piece)}\n\ndata: [DONE]\n\n".encode()
    head = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(body)}"
    return head.encode() + b"\r\n\r\n" + body


@asynccontextmanager
async def _late_endpoint() -> AsyncIterator[LateEndpoint]:
    found = LateEndpoint()
    server = await asyncio.start_server(found.serve, "127.0.0.1", 0)
    found.origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
    try:
        yield found
    finally:
        server.close()


async def _another_person(database: asyncpg.Connection, seed: Seed) -> Seed:
    person = uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2,$3,$2,$3,true,$4,$4,false,false,false,0)""",
        person,
        f"{person.hex}@runs.test",
        f"{person.hex}@runs.test".upper(),
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        seed.space,
        person,
    )
    return replace(seed, user=person)


async def _another_model_connection(
    database: asyncpg.Connection, seed: Seed, conversation: UUID
) -> None:
    """The conversation ``conversation`` ran in goes on with a second connection of its space."""
    connection = uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,
               default_model,status,base_url,secret_id)
           SELECT $2,space_id,'Second',kind,auth_kind,credential_scope,default_model,status,
                  base_url,secret_id
             FROM model_connections WHERE space_id=$1""",
        seed.space,
        connection,
    )
    await database.execute(
        """UPDATE threads SET model_connection_id=$2
            WHERE id=(SELECT thread_id FROM runs WHERE id=$1)""",
        conversation,
        connection,
    )


@pytest.mark.parametrize("apart", ["space", "person", "model connection"])
async def test_a_late_answer_reaches_nobody_outside_the_boundary_it_was_asked_in(
    database: asyncpg.Connection, apart: str
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    connections = OutboundConnections()
    seed = await seed_runs(database, 0)
    async with _late_endpoint() as endpoint, worker_pool(database, []) as pool:

        async def reply(run: UUID) -> str:
            runtime = Runtime(pool, vault)
            runtime.connections = connections
            assert await Runner(pool, runtime.execute).run_one()
            stored = await database.fetchval(
                "SELECT parts::text FROM messages WHERE run_id=$1 AND role='assistant'", run
            )
            assert isinstance(stored, str)
            return stored

        await answered_by(database, pool, seed, vault, endpoint.origin, secrets.token_urlsafe(16))
        first = await ask(database, seed, "the first question")
        assert "Answer to the first question" in await reply(first)
        await endpoint.say_it_again()

        if apart == "space":
            other = await seed_runs(database, 0)
            await answered_by(
                database, pool, other, vault, endpoint.origin, secrets.token_urlsafe(16)
            )
            second = await ask(database, other, "the second question")
        elif apart == "person":
            other = await _another_person(database, seed)
            second = await ask(database, other, "the second question")
        else:
            await _another_model_connection(database, seed, first)
            second = await ask_again(database, seed, first, "the second question")
        answered = await reply(second)
    await connections.aclose()
    assert "Answer to the second question" in answered
    assert "first question" not in answered
    assert endpoint.accepted == 2
