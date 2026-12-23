"""Stands in for signing in: every request is one known person, whose membership is still read."""

from __future__ import annotations

from uuid import UUID

from fastapi import Request

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.spaces import require_space


class FixedAuthentication(Authentication):
    def __init__(self, identity: Identity, pool: DatabasePool) -> None:
        self._identity = identity
        self._pool = pool

    async def require(self, request: Request) -> Identity:
        del request
        return self._identity

    async def require_member(self, request: Request, space: UUID) -> tuple[Identity, str]:
        identity = await self.require(request)
        return identity, await require_space(self._pool, identity, space)
