"""User-scoped Expo push registration and receipt polling."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.policy import Policy
from drover.push.expo_channel import (
    ExpoPushChannelProtocol,
    PushOutcome,
    is_well_formed_expo_token,
)

_LOG = logging.getLogger(__name__)
MAX_INSTALLATIONS_PER_PERSON = 10
MAX_TICKETS_PER_PASS = 50


class ExpoPushService:
    def __init__(self, pool: DatabasePool, policy: Policy) -> None:
        self._pool = pool
        self._policy = policy

    @property
    def is_allowed(self) -> bool:
        return self._policy.enabled("AllowExpoPush")

    async def turn_on(
        self,
        user_id: UUID,
        token: str,
        installation_id: UUID,
        session: UUID | None = None,
        proof: bytes | None = None,
    ) -> bool:
        if (
            not self.is_allowed
            or installation_id == UUID(int=0)
            or not is_well_formed_expo_token(token)
        ):
            return False
        scope = TenantScope(self._pool.raw_pool, TenantContext(user_id=user_id))
        async with scope.begin() as work:
            db = work.connection
            await db.fetch("SELECT id FROM sys.release_expo_push_token($1)", token)
            await db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"expo-push-registrations:{user_id}",
            )
            await db.execute(
                """DELETE FROM expo_push_registrations
                    WHERE token = $1 AND installation_id <> $2""",
                token,
                installation_id,
            )
            existing = await db.fetchval(
                "SELECT id FROM expo_push_registrations WHERE installation_id = $1",
                installation_id,
            )
            now = datetime.now(UTC)
            if existing is None:
                await db.execute(
                    """DELETE FROM expo_push_registrations
                        WHERE id IN (
                            SELECT id FROM expo_push_registrations
                             ORDER BY updated_at DESC, id DESC
                            OFFSET $1
                        )""",
                    MAX_INSTALLATIONS_PER_PERSON - 1,
                )
                await db.execute(
                    """INSERT INTO expo_push_registrations
                           (id, user_id, installation_id, token, created_at, updated_at, preview_session, preview_digest)
                       VALUES ($1, $2, $3, $4, $5, $5, $6, $7)""",
                    uuid7(),
                    user_id,
                    installation_id,
                    token,
                    now,
                    session,
                    proof,
                )
            else:
                await db.execute(
                    """UPDATE expo_push_registrations
                          SET token = $1,
                              updated_at = $2,
                              pending_ticket_id = NULL,
                              ticketed_at = NULL, preview_session=$4, preview_digest=$5
                        WHERE id = $3""",
                    token,
                    now,
                    existing,
                    session,
                    proof,
                )
            await work.commit()
        return True

    async def turn_off(self, user_id: UUID, installation_id: UUID) -> None:
        if installation_id == UUID(int=0):
            return
        scope = TenantScope(self._pool.raw_pool, TenantContext(user_id=user_id))
        async with scope.begin() as work:
            await work.connection.execute(
                "DELETE FROM expo_push_registrations WHERE installation_id = $1",
                installation_id,
            )
            await work.commit()


class ExpoPushReceipts:
    """Claims due Expo tickets across users via sys.claim_due_expo_push_receipts and applies outcomes."""

    def __init__(
        self,
        pool: DatabasePool,
        channel: ExpoPushChannelProtocol,
        policy: Policy,
    ) -> None:
        self._pool = pool
        self._channel = channel
        self._policy = policy

    async def check(self, now: datetime | None = None) -> int:
        if not self._policy.enabled("AllowExpoPush"):
            return 0
        at = now or datetime.now(UTC)
        claim_until = at + timedelta(minutes=5)
        async with TenantScope(self._pool.raw_pool, TenantContext()).begin() as work:
            due = await work.connection.fetch(
                """SELECT user_id, registration_id, ticket_id
                     FROM sys.claim_due_expo_push_receipts($1, $2, $3)""",
                at,
                claim_until,
                MAX_TICKETS_PER_PASS,
            )
            await work.commit()
        if not due:
            return 0
        receipts = await self._channel.read_receipts([str(row["ticket_id"]) for row in due])
        by_ticket = {receipt.ticket_id: receipt.outcome for receipt in receipts}
        handled = 0
        for row in due:
            outcome = by_ticket.get(str(row["ticket_id"]))
            if outcome is None:
                continue
            await self._apply(row["user_id"], row["registration_id"], outcome)
            handled += 1
        if handled > 0:
            _LOG.info("Read %d Expo push receipts", handled)
        return handled

    async def _apply(self, user_id: UUID, registration_id: UUID, outcome: PushOutcome) -> None:
        scope = TenantScope(self._pool.raw_pool, TenantContext(user_id=user_id))
        async with scope.begin() as work:
            if outcome is PushOutcome.SUBSCRIPTION_GONE:
                await work.connection.execute(
                    "DELETE FROM expo_push_registrations WHERE id = $1",
                    registration_id,
                )
            elif outcome is PushOutcome.DELIVERED:
                await work.connection.execute(
                    """UPDATE expo_push_registrations
                          SET pending_ticket_id = NULL, ticketed_at = NULL
                        WHERE id = $1""",
                    registration_id,
                )
            await work.commit()
