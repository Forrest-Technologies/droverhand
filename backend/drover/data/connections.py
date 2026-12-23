"""Pooled connections that hand themselves back clean without a round trip of their own."""

from __future__ import annotations

from typing import TYPE_CHECKING

import asyncpg

if TYPE_CHECKING:
    from asyncpg.protocol.protocol import BaseProtocol

    _Connection = asyncpg.Connection[asyncpg.Record]
else:
    # asyncpg's classes are generic in its type stubs only.
    _Connection = asyncpg.Connection

# What asyncpg sends to end a transaction that is not nested in another.
_ENDINGS = frozenset({"COMMIT;", "ROLLBACK;"})


class ScopedConnection(_Connection):
    """A session whose reset can travel with the statement that ends its transaction.

    A pool resets a session (advisory locks, cursors, listeners, settings) when it takes the
    connection back, which costs one more round trip after every COMMIT. A tenant transaction is
    all its connection is taken for, so the same reset is sent in the same message instead.

    The pool still resets on release unless that reset was the last thing the session did, so a
    failed ending, a cancel or any later statement gets the ordinary reset. Code that keeps
    session state across transactions (an advisory lock, a listener) never asks for this.
    """

    _protocol: BaseProtocol[asyncpg.Record]
    _reset_at_end = False
    _clean_at: int | None = None

    def reset_at_transaction_end(self) -> None:
        """Make the next transaction the last thing this session does before its release."""
        self._reset_at_end = True

    async def execute(
        self,
        query: str,
        *args: object,
        timeout: float | None = None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> str:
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
