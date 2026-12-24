"""Tell a database that was away for a moment from work that will never succeed."""

from __future__ import annotations

import traceback
from collections.abc import Iterator

import asyncpg

# The database was away, restarting, out of room, or chose this transaction to give way, its schema
# changed under a prepared statement, it was a standby for a moment, or it ended a session whose
# transaction stood still or took too long. The same work can succeed when it is tried again. Any
# other refusal is a statement that never will.
_AWAY = (
    asyncpg.PostgresConnectionError,
    asyncpg.OperatorInterventionError,
    asyncpg.InsufficientResourcesError,
    asyncpg.TransactionRollbackError,
    asyncpg.LockNotAvailableError,
    asyncpg.InvalidCachedStatementError,
    asyncpg.OutdatedSchemaCacheError,
    asyncpg.ReadOnlySQLTransactionError,
    asyncpg.IdleInTransactionSessionTimeoutError,
    asyncpg.TransactionTimeoutError,
)
# asyncpg says that a connection is gone, and that it was used wrongly, with one class. Only its
# words tell them apart.
_GONE = (
    "connection is closed",
    "connection has been released",
    "pool is closing",
    "pool is closed",
)


def causes(error: BaseException) -> Iterator[BaseException]:
    """The error and what led to it, nearest first, as Python shows them: what ``raise ... from
    None`` hides did not lead to it."""
    seen: BaseException | None = error
    for _ in range(8):
        if seen is None:
            return
        yield seen
        seen = seen.__cause__ or (None if seen.__suppress_context__ else seen.__context__)


def database_was_away(error: BaseException) -> bool:
    """Whether the error, or what led to it, is one the same database work can get past later."""
    return any(_away(seen) for seen in causes(error))


def statement_was_cancelled(error: BaseException) -> bool:
    """Whether the server cancelled the statement, as it does when the time limit that work set for
    itself runs out. The database is there, and the same work may run out of time again."""
    return any(isinstance(seen, asyncpg.QueryCanceledError) for seen in causes(error))


def _away(error: BaseException) -> bool:
    if isinstance(error, _AWAY):
        return True
    if isinstance(error, asyncpg.InterfaceError):
        return any(words in str(error) for words in _GONE)
    return isinstance(error, OSError) and _met_by_asyncpg(error)


def _met_by_asyncpg(error: BaseException) -> bool:
    """Whether a connection to the database raised it. A command that took too long and a refused
    or reset connection are the same classes as any other network error, so the frames it passed
    say whose it was."""
    return any(
        str(frame.f_globals.get("__name__", "")).partition(".")[0] == "asyncpg"
        for frame, _ in traceback.walk_tb(error.__traceback__)
    )
