"""Phone connection lifecycle with encrypted keys and provider tests outside transactions."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.spaces import require_space
from drover.vault import Vault
from drover.voice.contracts import PhoneConnectionRequest, PhoneKeyRequest
from drover.voice.protocols import PhoneProvider

_KIND = "phone_caller_key"
_REFUSED = "The operator of this server has not allowed phone calls."


def phone_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    providers: Mapping[str, PhoneProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/phone-connections")
    service = PhoneConnections(pool, vault, policy, providers)

    async def access(request: Request, space: UUID, *, write: bool = False) -> UUID:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space)
        if write and role not in {"owner", "admin"}:
            raise Problem(403)
        return identity.user_id

    @router.get("")
    @router.get("/")
    async def read(request: Request, space_id: UUID) -> dict[str, object]:
        user = await access(request, space_id)
        return await service.read(space_id, user)

    @router.post("")
    @router.post("/")
    async def connect(
        request: Request, space_id: UUID, body: PhoneConnectionRequest
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        return await service.connect(space_id, user, body)

    @router.post("/{kind}/key")
    async def replace(
        request: Request, space_id: UUID, kind: str, body: PhoneKeyRequest
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        return await service.replace(space_id, user, kind, body)

    @router.delete("/{kind}", status_code=204)
    async def disconnect(request: Request, space_id: UUID, kind: str) -> Response:
        user = await access(request, space_id, write=True)
        await service.disconnect(space_id, user, kind)
        return Response(status_code=204)

    @router.post("/{kind}/test")
    async def test(request: Request, space_id: UUID, kind: str) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        return await service.test(space_id, user, kind)

    return router


class PhoneConnections:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        policy: Policy,
        providers: Mapping[str, PhoneProvider],
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._providers = dict(providers)

    def _scope(self, space: UUID, user: UUID) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space, user))

    async def read(self, space: UUID, user: UUID) -> dict[str, object]:
        async with self._scope(space, user).begin() as work:
            rows = await work.connection.fetch("SELECT * FROM phone_connections ORDER BY kind")
        return {
            "connections": [self._view(row) for row in rows],
            "kinds": [self._kind(provider) for provider in self._providers.values()],
            "phoneCallsAllowed": self._policy.enabled("AllowPhoneCalls"),
        }

    async def connect(
        self, space: UUID, user: UUID, body: PhoneConnectionRequest
    ) -> dict[str, object]:
        self._allowed()
        kind = (body.kind or "").strip()
        provider = self._providers.get(kind)
        if provider is None:
            raise Problem(400, f"The kind {kind} is not available on this server.")
        key = _key(body.apiKey.get_secret_value() if body.apiKey else None)
        async with self._scope(space, user).begin() as work:
            await _require_admin(work, space, user)
            if await work.connection.fetchval(
                "SELECT true FROM phone_connections WHERE kind=$1", kind
            ):
                raise Problem(409, f"{provider.display_name} is already connected in this space.")
            secret = await self._vault.store(work, space, user, _KIND, key)
            row = await work.connection.fetchrow(
                """INSERT INTO phone_connections
                (id,space_id,kind,key_secret_id,status,created_by_user_id)
                VALUES($1,$2,$3,$4,'pending',$5)
                ON CONFLICT(space_id,kind) DO NOTHING RETURNING *""",
                uuid4(),
                space,
                kind,
                secret,
                user,
            )
            if row is None:
                raise Problem(409, f"{provider.display_name} is already connected in this space.")
            await _audit(work, space, user, "phone_caller.connected", row["id"])
            await work.commit()
        return self._view(row)

    async def replace(
        self, space: UUID, user: UUID, kind: str, body: PhoneKeyRequest
    ) -> dict[str, object]:
        self._allowed()
        key = _key(body.apiKey.get_secret_value() if body.apiKey else None)
        async with self._scope(space, user).begin() as work:
            await _require_admin(work, space, user)
            row = await work.connection.fetchrow(
                "SELECT * FROM phone_connections WHERE kind=$1 FOR UPDATE", kind.strip()
            )
            if row is None:
                raise Problem(404)
            secret = await self._vault.store(work, space, user, _KIND, key)
            updated = await work.connection.fetchrow(
                """UPDATE phone_connections SET key_secret_id=$2,status='pending',
                tested_at=NULL,last_error=NULL,updated_at=now() WHERE id=$1 RETURNING *""",
                row["id"],
                secret,
            )
            if row["key_secret_id"]:
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind=$2", row["key_secret_id"], _KIND
                )
            await _audit(work, space, user, "phone_caller.key_replaced", row["id"])
            await work.commit()
        if updated is None:
            raise Problem(409)
        return self._view(updated)

    async def disconnect(self, space: UUID, user: UUID, kind: str) -> None:
        self._allowed()
        async with self._scope(space, user).begin() as work:
            await _require_admin(work, space, user)
            row = await work.connection.fetchrow(
                "SELECT * FROM phone_connections WHERE kind=$1 FOR UPDATE", kind.strip()
            )
            if row is None:
                raise Problem(404)
            await work.connection.execute("DELETE FROM phone_connections WHERE id=$1", row["id"])
            if row["key_secret_id"]:
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind=$2", row["key_secret_id"], _KIND
                )
            await _audit(work, space, user, "phone_caller.disconnected", row["id"])
            await work.commit()

    async def test(self, space: UUID, user: UUID, kind: str) -> dict[str, object]:
        self._allowed()
        normalized = kind.strip()
        provider = self._providers.get(normalized)
        async with self._scope(space, user).begin() as work:
            await _require_admin(work, space, user)
            row = await work.connection.fetchrow(
                "SELECT * FROM phone_connections WHERE kind=$1", normalized
            )
            if row is None:
                raise Problem(404)
            if provider is not None:
                key = await self._vault.reveal(work, space, row["key_secret_id"], _KIND)
                asked = (row["id"], row["key_secret_id"])
        succeeded: bool
        failure: str | None
        message: str
        if provider is None:
            succeeded, failure, message = (
                False,
                "rejected",
                "This server has no adapter for that kind of phone connection.",
            )
        else:
            answer = await provider.test(key)
            succeeded, failure, message = answer.succeeded, answer.failure, answer.message
        async with self._scope(space, user).begin() as work:
            await _require_admin(work, space, user)
            current = await work.connection.fetchrow(
                "SELECT * FROM phone_connections WHERE kind=$1 FOR UPDATE", normalized
            )
            if (
                provider is not None
                and current is not None
                and (current["id"], current["key_secret_id"]) == asked
            ):
                if succeeded or failure != "retry_later":
                    status = "ready" if succeeded else "failed"
                    last = None if succeeded else message[:1000]
                    current = await work.connection.fetchrow(
                        """UPDATE phone_connections SET status=$2,tested_at=now(),
                        last_error=$3,updated_at=now() WHERE id=$1 RETURNING *""",
                        current["id"],
                        status,
                        last,
                    )
                else:
                    current = await work.connection.fetchrow(
                        """UPDATE phone_connections SET tested_at=now(),updated_at=now()
                        WHERE id=$1 RETURNING *""",
                        current["id"],
                    )
                await work.commit()
        if current is None:
            raise Problem(404)
        return {
            "succeeded": succeeded,
            "failure": failure,
            "message": message,
            "connection": self._view(current),
        }

    def _view(self, row: asyncpg.Record | Mapping[str, object]) -> dict[str, object]:
        provider = self._providers.get(str(row["kind"]))
        capabilities = list(provider.capabilities) if provider else []
        return {
            "kind": row["kind"],
            "displayName": provider.display_name if provider else row["kind"],
            "hasKey": row["key_secret_id"] is not None,
            "status": row["status"],
            "testedAt": row["tested_at"],
            "lastError": row["last_error"],
            "capabilities": capabilities,
            "tools": list(provider.tools) if provider and row["status"] == "ready" else [],
        }

    @staticmethod
    def _kind(provider: PhoneProvider) -> dict[str, object]:
        return {
            "kind": provider.kind,
            "displayName": provider.display_name,
            "keyHint": provider.key_hint,
            "capabilities": list(provider.capabilities),
            "tools": list(provider.tools),
        }

    def _allowed(self) -> None:
        if not self._policy.enabled("AllowPhoneCalls"):
            raise Problem(400, _REFUSED)


def _key(value: str | None) -> str:
    key = (value or "").strip()
    if not key or len(key) > 512 or any(character.isspace() for character in key):
        raise Problem(400, "Paste the key without spaces or line breaks.")
    return key


async def _require_admin(work: TenantWork, space: UUID, user: UUID) -> None:
    if not await work.connection.fetchval(
        """SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2
           AND role IN ('owner','admin') FOR SHARE""",
        space,
        user,
    ):
        raise Problem(403)


async def _audit(work: TenantWork, space: UUID, user: UUID, action: str, target: UUID) -> None:
    await work.connection.execute(
        """INSERT INTO audit_log
        (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,$4,'phone_caller',$5,'{}')""",
        uuid4(),
        space,
        user,
        action,
        target,
    )
