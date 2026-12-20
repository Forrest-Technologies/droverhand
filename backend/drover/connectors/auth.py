from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from uuid import UUID

from fastapi import Request

from drover.accounts.credentials import Tickets
from drover.connectors.contracts import ConnectorRefreshRequest
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7

ACCESS_SECONDS = 10 * 60
REFRESH_SECONDS = 30 * 86400


@dataclass(frozen=True, slots=True)
class ConnectorIdentity:
    space_id: UUID
    user_id: UUID
    connector_id: UUID
    credential_stamp: UUID


class ConnectorAuthentication:
    def __init__(self, pool: DatabasePool, tickets: Tickets) -> None:
        self._pool = pool
        self._tickets = tickets

    def issue(self, identity: ConnectorIdentity) -> dict[str, object]:
        payload = json.dumps(
            {name: str(value) for name, value in asdict(identity).items()}, separators=(",", ":")
        ).encode()
        return {
            "tokenType": "Bearer",
            "accessToken": self._tickets.protect("connector.access", (), payload),
            "expiresIn": ACCESS_SECONDS,
            "refreshToken": self._tickets.protect("connector.refresh", (), payload),
        }

    async def require(self, request: Request) -> ConnectorIdentity:
        authorization = request.headers.get("authorization", "")
        if not authorization.lower().startswith("bearer "):
            raise Problem(401)
        identity = self._read("connector.access", authorization[7:], ACCESS_SECONDS)
        if identity is None or not await self._current(identity):
            raise Problem(401)
        return identity

    async def refresh(self, request: ConnectorRefreshRequest) -> dict[str, object]:
        identity = self._read("connector.refresh", request.refreshToken, REFRESH_SECONDS)
        if identity is None:
            raise Problem(401)
        renewed = await self._rotate(identity)
        if renewed is None:
            raise Problem(401)
        return self.issue(renewed)

    def _read(self, purpose: str, token: str, ttl: int) -> ConnectorIdentity | None:
        payload = self._tickets.unprotect(purpose, (), token, ttl=ttl)
        if payload is None:
            return None
        try:
            value = json.loads(payload)
            identity = ConnectorIdentity(
                UUID(value["space_id"]),
                UUID(value["user_id"]),
                UUID(value["connector_id"]),
                UUID(value["credential_stamp"]),
            )
            if any(identifier.int == 0 for identifier in asdict(identity).values()):
                return None
            return identity
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None

    async def _current(self, identity: ConnectorIdentity) -> bool:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(identity.space_id, identity.user_id)
        ).begin() as work:
            current = await work.connection.fetchrow(
                """SELECT c.credential_stamp,c.refresh_confirmed
                     FROM connectors c JOIN memberships m
                       ON m.space_id=c.space_id AND m.user_id=c.audience_user_id
                     WHERE c.id=$1 AND c.paired_at IS NOT NULL""",
                identity.connector_id,
            )
            if current is None or current["credential_stamp"] != identity.credential_stamp:
                return False
            if not current["refresh_confirmed"]:
                confirmed = await work.connection.fetchval(
                    """UPDATE connectors SET refresh_confirmed=true
                       WHERE id=$1 AND credential_stamp=$2
                       RETURNING true""",
                    identity.connector_id,
                    identity.credential_stamp,
                )
                if not confirmed:
                    return False
                await work.commit()
        return True

    async def _rotate(self, identity: ConnectorIdentity) -> ConnectorIdentity | None:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(identity.space_id, identity.user_id)
        ).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT c.credential_stamp,c.refresh_previous_stamp,c.refresh_confirmed
                     FROM connectors c
                     JOIN memberships m ON m.space_id=c.space_id
                       AND m.user_id=c.audience_user_id
                     WHERE c.id=$1 AND c.paired_at IS NOT NULL FOR UPDATE""",
                identity.connector_id,
            )
            if row is None:
                return None
            current = row["credential_stamp"]
            if current == identity.credential_stamp:
                stamp = uuid7()
                await work.connection.execute(
                    """UPDATE connectors
                       SET credential_stamp=$1,refresh_previous_stamp=$2,refresh_confirmed=false
                       WHERE id=$3""",
                    stamp,
                    current,
                    identity.connector_id,
                )
                await work.commit()
            elif (
                row["refresh_previous_stamp"] == identity.credential_stamp
                and not row["refresh_confirmed"]
            ):
                return ConnectorIdentity(
                    identity.space_id,
                    identity.user_id,
                    identity.connector_id,
                    current,
                )
            else:
                stamp = uuid7()
                await work.connection.execute(
                    """UPDATE connectors
                       SET credential_stamp=$1,refresh_previous_stamp=NULL,refresh_confirmed=true
                       WHERE id=$2""",
                    stamp,
                    identity.connector_id,
                )
                await work.commit()
                return None
        return ConnectorIdentity(
            identity.space_id,
            identity.user_id,
            identity.connector_id,
            stamp,
        )
