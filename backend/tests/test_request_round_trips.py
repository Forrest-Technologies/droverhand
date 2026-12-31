"""How many statements a deployed server sends for the requests a client makes most.

Every statement is a round trip to the database, and the round trips are nearly all of what a
request costs. Each test names the statements in order, so a change that adds one fails here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from uuid import UUID

import asyncpg
import httpx
import pytest
from isolation_harness import server_dsn
from test_message_send_keys import _ready

from drover.accounts.service import Accounts
from drover.data import DatabasePool

# A transaction opens with its tenant in one message.
_OPENED = "BEGIN;\nSELECT set_config('drover.space_id'"
# Signing the request in: a transaction with the person set and the space still unknown.
_SIGNED_IN = (
    _OPENED,
    "FROM users u JOIN user_sessions s",
    "ROLLBACK;",
)


@pytest.fixture
async def server_pool(database: asyncpg.Connection) -> AsyncIterator[DatabasePool]:
    """The pool a server opens, with its connection class, as the role a server has.

    The shared app_pool fixture has plain connections and sends SET ROLE each time one is taken,
    so it sends more than a server does. One connection, so that one log sees every statement.
    """
    dsn = server_dsn(str(await database.fetchval("SELECT current_database()")))
    role = f"{'&' if '?' in dsn else '?'}role=drover_app"
    pool = await DatabasePool.open(dsn + role, max_size=1)
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def sent(server_pool: DatabasePool) -> list[str]:
    """Every statement the server sends, in order."""
    statements: list[str] = []
    async with server_pool.acquire() as connection:
        assert await connection.fetchval("SELECT current_user") == "drover_app"
        connection.add_query_logger(lambda entry: statements.append(entry.query))
    return statements


def _were(sent: list[str], *expected: str) -> None:
    """The statements are exactly these, each known by words only it has."""
    shown = "\n---\n".join(sent)
    assert len(sent) == len(expected), f"{len(sent)} statements, not {len(expected)}:\n{shown}"
    for statement, words in zip(sent, expected, strict=True):
        assert words in statement, f"expected {words!r} in:\n{statement}"


async def _get(client: httpx.AsyncClient, sent: list[str], path: str) -> None:
    """Ask twice and keep the second: the first also prepares each statement on the connection."""
    for _ in range(2):
        sent.clear()
        assert (await client.get(path)).status_code == 200


async def test_reading_a_bot(
    database: asyncpg.Connection, server_pool: DatabasePool, sent: list[str], tmp_path: Path
) -> None:
    client, _account, space, bot, _path = await _ready(database, server_pool, tmp_path)
    async with aclosing(client):
        await _get(client, sent, f"/api/spaces/{space}/bots/{bot}")
    _were(
        sent,
        *_SIGNED_IN,
        _OPENED,
        "LEFT JOIN bot_pins p ON (p.space_id, p.bot_id) = (b.space_id, b.id)",
        "COMMIT;",
    )
    assert "AND b.id=$1" in sent[-2]


async def test_listing_threads(
    database: asyncpg.Connection, server_pool: DatabasePool, sent: list[str], tmp_path: Path
) -> None:
    client, _account, space, _bot, _path = await _ready(database, server_pool, tmp_path)
    async with aclosing(client):
        await _get(client, sent, f"/api/spaces/{space}/threads")
    _were(
        sent,
        *_SIGNED_IN,
        _OPENED,
        "FROM (SELECT * FROM threads t",
        "ROLLBACK;",
    )


async def test_a_page_of_messages(
    database: asyncpg.Connection, server_pool: DatabasePool, sent: list[str], tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, server_pool, tmp_path)
    async with aclosing(client):
        assert (await client.post(path, json={"text": "Hello"})).status_code == 202
        await _get(client, sent, f"{path}/page")
        page = (
            *_SIGNED_IN,
            _OPENED,
            "SELECT role,position FROM messages",  # where the page starts
            "AS steerable_run_id",  # the page's messages
            "AS versions",  # with which of the things below the page has any of
        )
        _were(sent, *page, "ROLLBACK;")

        # Each thing beside a message is read only for a page that has one.
        message = (await client.get(path)).json()[0]["id"]
        assert (await client.put(f"{path}/{message}/reactions/love")).status_code == 200
        await _get(client, sent, f"{path}/page")
        _were(sent, *page, "FROM message_reactions WHERE message_id=ANY", "ROLLBACK;")


async def test_posting_a_message(
    database: asyncpg.Connection, server_pool: DatabasePool, sent: list[str], tmp_path: Path
) -> None:
    client, _account, _space, _bot, path = await _ready(database, server_pool, tmp_path)

    async def post() -> UUID:
        sent.clear()
        answer = await client.post(path, json={"text": "Hello"})
        assert answer.status_code == 202
        return UUID(answer.json()["run"]["id"])

    async with aclosing(client):
        started = await post()
        # While a run is active, a message waits for it. The first of these two also prepares.
        assert await post() == started
        assert await post() == started
        _were(
            sent,
            *_SIGNED_IN,
            _OPENED,
            "FROM threads WHERE id=$1 FOR UPDATE",
            "last_event_seq FROM runs WHERE thread_id=$1",  # the active run
            "INSERT INTO messages",
            "UPDATE threads SET last_activity_at",  # with the signal to the person's clients
            "r.error::text AS error_text",  # the run the answer shows
            "COMMIT;",
        )

        # With no run active, a message starts one.
        await database.execute("UPDATE runs SET status='completed',finished_at=now()")
        assert await post() != started
        _were(
            sent,
            *_SIGNED_IN,
            _OPENED,
            "FROM threads WHERE id=$1 FOR UPDATE",
            "last_event_seq FROM runs WHERE thread_id=$1",  # no active run
            "FROM bots b LEFT JOIN LATERAL",  # the bot can answer, and the last message
            "INSERT INTO messages",
            "INSERT INTO runs",  # with its first event and the worker's wake
            "UPDATE threads SET last_activity_at",  # with the bot's initiative and the signal
            "r.error::text AS error_text",  # the run the answer shows
            "COMMIT;",
        )


async def test_signing_in_a_request_whose_cookie_is_due_for_renewal(
    database: asyncpg.Connection, server_pool: DatabasePool, sent: list[str], tmp_path: Path
) -> None:
    client, account, space, _bot, _path = await _ready(database, server_pool, tmp_path)
    await client.aclose()
    accounts = Accounts(server_pool)
    for _ in range(2):
        sent.clear()
        assert await accounts.check_session(account, space=space, renew=True) == (True, "owner")
    _were(
        sent,
        _OPENED,
        "UPDATE user_sessions SET last_seen_at",  # with the session, the person and the role
        "COMMIT;",
    )
