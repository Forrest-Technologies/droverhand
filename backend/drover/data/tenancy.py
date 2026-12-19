"""Tenant identity and transaction-local PostgreSQL scope."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from types import TracebackType
from typing import Self
from uuid import UUID

import asyncpg
from asyncpg.transaction import Transaction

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
            self._connection = await self._pool.acquire()
            self._transaction = self._connection.transaction()
            await self._transaction.start()
            await self._connection.execute(
                "SELECT set_config('drover.space_id', $1, true), "
                "set_config('drover.user_id', $2, true)",
                str(self._context.space_id) if self._context.space_id is not None else "",
                str(self._context.user_id) if self._context.user_id is not None else "",
            )
            return self
        except BaseException:
            await self._release_after_failed_entry()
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
        del exception_type, exception, traceback
        await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._transaction is not None and not self._committed:
                await self._transaction.rollback()
        finally:
            try:
                if self._connection is not None:
                    await self._pool.release(self._connection)
            finally:
                _open_scopes.reset(self._scope_token)

    async def _release_after_failed_entry(self) -> None:
        try:
            if self._transaction is not None:
                await self._transaction.rollback()
        finally:
            try:
                if self._connection is not None:
                    await self._pool.release(self._connection)
            finally:
                self._closed = True
                _open_scopes.reset(self._scope_token)
