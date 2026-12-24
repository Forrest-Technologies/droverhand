"""Tenant identity and transaction-local PostgreSQL scope."""

from __future__ import annotations

import logging
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from types import TracebackType
from typing import Self
from uuid import UUID

import asyncpg
from asyncpg.transaction import Transaction

_LOG = logging.getLogger(__name__)
_open_scopes: ContextVar[int] = ContextVar("drover_open_tenant_scopes", default=0)
_rehearsing: ContextVar[bool] = ContextVar("drover_tenant_scope_rehearsal", default=False)


@contextmanager
def rehearsal() -> Iterator[None]:
    """Nothing a scope does inside the block is kept: its commit rolls back instead.

    A scope can still read, and lock what it reads, so a caller can be checked exactly as usual.
    A scope that changed something says so when it tries to commit, which stops the work there.
    """
    token = _rehearsing.set(True)
    try:
        yield
    finally:
        _rehearsing.reset(token)


class TenantScopeError(RuntimeError):
    """Raised when tenant work would run without one unambiguous tenant."""


@dataclass(frozen=True, slots=True)
class TenantContext:
    space_id: UUID | None = None
    user_id: UUID | None = None

    def __post_init__(self) -> None:
        if (self.space_id is not None and self.space_id.int == 0) or (
            self.user_id is not None and self.user_id.int == 0
        ):
            raise ValueError("Tenant space and user identifiers must not be empty.")


def _written(value: UUID | None) -> str:
    if value is None:
        return ""
    if not isinstance(value, UUID):
        raise TypeError("A tenant identifier must be a UUID.")
    return str(UUID(int=value.int))


def _identity(context: TenantContext) -> str:
    """The statement that sets the tenant until the transaction ends, with its values in the text.

    Everywhere else a value is a parameter. Here it cannot be: PostgreSQL takes several statements
    in one message only without parameters, and this one travels with BEGIN. The invariant that
    makes it safe is that nothing a caller wrote reaches the text. Each value is a UUID object, or
    refused, and is written from its 128-bit number: 36 characters of hex digits and dashes, or
    nothing. Never add a value of another type.
    """
    space, user = _written(context.space_id), _written(context.user_id)
    return (
        f"SELECT set_config('drover.space_id', '{space}', true), "
        f"set_config('drover.user_id', '{user}', true)"
    )


def tenant_scope_is_open() -> bool:
    return _open_scopes.get() > 0


class TenantScope:
    """Create the only transaction in which repositories may access tenant data."""

    def __init__(
        self,
        pool: asyncpg.Pool[asyncpg.Record],
        context: TenantContext,
    ) -> None:
        self._pool = pool
        self._context = context

    def begin(self) -> TenantWork:
        if tenant_scope_is_open():
            raise TenantScopeError("A TenantScope is already open. Scopes do not nest.")
        token = _open_scopes.set(_open_scopes.get() + 1)
        return TenantWork(self._pool, self._context, token)


class TenantWork:
    """One tenant transaction that rolls back unless commit succeeds."""

    def __init__(
        self,
        pool: asyncpg.Pool[asyncpg.Record],
        context: TenantContext,
        scope_token: Token[int],
    ) -> None:
        self._pool = pool
        self._context = context
        self._scope_token = scope_token
        self._connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record] | None = None
        self._transaction: Transaction | None = None
        self._committed = False
        self._closed = False

    @property
    def connection(self) -> asyncpg.pool.PoolConnectionProxy[asyncpg.Record]:
        if self._connection is None or self._closed or self._committed:
            raise TenantScopeError("Enter the TenantScope before using its connection.")
        return self._connection

    async def __aenter__(self) -> Self:
        try:
            identity = _identity(self._context)
            self._connection = await self._pool.acquire()
            self._transaction = self._connection.transaction()
            # A pool opened by DatabasePool hands out ScopedConnection, which sets the identity in
            # the message that begins the transaction. Any other connection takes a second one.
            start_scope = getattr(self._connection, "start_scope", None)
            if start_scope is not None:
                await start_scope(self._transaction, identity)
            else:
                await self._transaction.start()
                await self._connection.execute(identity)
            return self
        except BaseException:
            await _without_masking(self._release_after_failed_entry())
            raise

    async def commit(self) -> None:
        if self._transaction is None or self._closed:
            raise TenantScopeError("The TenantScope is not open.")
        if self._committed:
            raise TenantScopeError("The TenantScope was already committed.")
        if _rehearsing.get():
            changed = self._connection is not None and await self._connection.fetchval(
                "SELECT pg_current_xact_id_if_assigned() IS NOT NULL"
            )
            await self._transaction.rollback()
            self._committed = True
            if changed:
                raise TenantScopeError("A rehearsed TenantScope keeps no change.")
            return
        await self._transaction.commit()
        self._committed = True

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exception_type, traceback
        if exception is None:
            await self.close()
            return
        await _without_masking(self.close())

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if not self._committed:
                await self._roll_back()
        finally:
            try:
                if self._connection is not None:
                    await self._pool.release(self._connection)
            finally:
                _open_scopes.reset(self._scope_token)

    async def _roll_back(self) -> None:
        if self._transaction is None or self._connection is None:
            return
        try:
            await self._transaction.rollback()
        except asyncpg.InterfaceError:
            # BEGIN or COMMIT was interrupted, by a cancel or an error, so asyncpg no longer
            # tracks the transaction and refuses to roll it back. The server may still hold it
            # open; end it here, after any cancel in flight settles, rather than leave the pool's
            # reset to find it.
            if self._connection.is_closed():
                return
            await self._connection.execute("ROLLBACK")

    async def _release_after_failed_entry(self) -> None:
        try:
            await self._roll_back()
        finally:
            try:
                if self._connection is not None:
                    await self._pool.release(self._connection)
            finally:
                self._closed = True
                _open_scopes.reset(self._scope_token)


async def _without_masking(cleanup: Coroutine[object, object, None]) -> None:
    """Clean up after a failure without letting the cleanup's own error replace it.

    The failure in flight, a cancel included, is what the caller must see: a cancel turned
    into an ordinary error is a stop that never happens. The pool has reset or discarded the
    connection by the time a cleanup fails, so nothing is left open.
    """
    try:
        await cleanup
    except Exception as error:  # noqa: BLE001 - the failure in flight is re-raised by the caller.
        _LOG.warning("A failed TenantScope did not roll back cleanly (%s)", type(error).__name__)
