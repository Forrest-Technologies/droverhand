"""Pooled connections that open and leave a tenant transaction without round trips of their own."""

from __future__ import annotations

from typing import TYPE_CHECKING

import asyncpg
from asyncpg.transaction import Transaction

if TYPE_CHECKING:
    from asyncpg.protocol.protocol import BaseProtocol

    _Connection = asyncpg.Connection[asyncpg.Record]
else:
    # asyncpg's classes are generic in its type stubs only.
    _Connection = asyncpg.Connection

# What asyncpg sends to start, and to end, a transaction that is not nested in another.
_BEGINNING = "BEGIN;"
_ENDINGS = frozenset({"COMMIT;", "ROLLBACK;"})


class ScopedConnection(_Connection):
    """A session that sets a transaction's identity as it begins, and resets as it ends.

    A tenant transaction must set its identity before anything else, which costs one more round
    trip after every BEGIN, so that statement is sent in the same message. asyncpg still starts
    the transaction and so still tracks it: only the text of that one message is longer.

    A pool resets a session (advisory locks, cursors, listeners, settings) when it takes the
    connection back, which costs one more round trip after every COMMIT. A tenant transaction is
    all its connection is taken for, so the same reset is sent in the same message instead.

    The pool still resets on release unless that reset was the last thing the session did, so a
    failed ending, a cancel or any later statement gets the ordinary reset. Code that keeps
    session state across transactions (an advisory lock, a listener) never asks for this.
    """

    _protocol: BaseProtocol[asyncpg.Record]
    _opening: str | None = None
    _reset_at_end = False
    _clean_at: int | None = None

    async def start_scope(self, transaction: Transaction, opening: str) -> None:
        """Start ``transaction`` with ``opening`` as its first statement, as the last thing this
        session is used for before its release.

        ``opening`` never outlives this call, so no other transaction can start with it.
        """
        self._reset_at_end = True
        self._opening = opening
        try:
            await transaction.start()
            if self._opening is not None:
                # asyncpg started the transaction in other words than these.
                await super().execute(self._opening)
        finally:
            self._opening = None

    async def execute(
        self,
        query: str,
        *args: object,
        timeout: float | None = None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> str:
        if self._opening is not None and query == _BEGINNING:
            opening, self._opening = self._opening, None
            return await super().execute(f"{query}\n{opening}", timeout=timeout)
        if not self._reset_at_end or query not in _ENDINGS:
            return await super().execute(query, *args, timeout=timeout)
        self._reset_at_end = False
        protocol, before = self._protocol, self._protocol.queries_count
        status = await super().execute(f"{query}\n{super().get_reset_query()}", timeout=timeout)
        if protocol.queries_count == before + 1:
            self._clean_at = before + 1
        return status

    async def reset(
        self,
        *,
        timeout: float | None = None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> None:
        self._reset_at_end = False
        await super().reset(timeout=timeout)

    def get_reset_query(self) -> str:
        if self._clean_at == self._protocol.queries_count:
            return ""
        return super().get_reset_query()
