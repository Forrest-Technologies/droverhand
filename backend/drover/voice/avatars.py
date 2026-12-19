"""Simli and Talking Avatar connection settings with encrypted space-scoped keys."""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi import APIRouter, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.spaces import require_space
from drover.vault import Vault
from drover.voice.contracts import AvatarKeyRequest
from drover.voice.protocols import AvatarProvider, SimliProvider
from drover.voice.providers import VoiceProviderError

_SHARED = UUID(int=0)
_UNAVAILABLE = "Live avatars are disabled on this server."


def avatar_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    simli: SimliProvider | None,
    talking_avatar: AvatarProvider | None,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/voice")
    service = AvatarConnections(pool, vault, policy)

    async def admin(request: Request, space: UUID) -> UUID:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        return identity.user_id

    @router.get("/simli")
    @router.get("/simli/")
    async def simli_settings(request: Request, space_id: UUID) -> dict[str, bool]:
        user = await admin(request, space_id)
        return await service.settings(space_id, user, "simli_key", simli is not None)

    @router.put("/simli/key")
    async def save_simli(
        request: Request, space_id: UUID, body: AvatarKeyRequest
    ) -> dict[str, bool]:
        user = await admin(request, space_id)
        if simli is None:
            raise Problem(400, _UNAVAILABLE)
        key = _key(body.apiKey.get_secret_value(), "Simli")
        try:
            await simli.faces(key)
        except VoiceProviderError as error:
            raise Problem(400, str(error)) from error
        await service.save(space_id, user, "simli_key", key, "simli")
        return {"available": True, "connected": True}

    @router.delete("/simli/key")
    async def delete_simli(request: Request, space_id: UUID) -> dict[str, bool]:
        user = await admin(request, space_id)
        await service.disconnect(space_id, user, "simli_key", "simli")
        return {"available": service.available and simli is not None, "connected": False}

    @router.get("/simli/faces")
    async def faces(request: Request, space_id: UUID) -> list[dict[str, object]]:
        user = await admin(request, space_id)
        if not service.available or simli is None:
            raise Problem(400, _UNAVAILABLE)
        key = await service.reveal(space_id, user, "simli_key")
        if key is None:
            raise Problem(400, "Connect Simli in Voice settings to list your faces.")
        try:
            return [{"id": identifier, "name": name} for identifier, name in await simli.faces(key)]
        except VoiceProviderError as error:
            raise Problem(400, str(error)) from error

    @router.get("/talking-avatar")
    @router.get("/talking-avatar/")
    async def talking_settings(request: Request, space_id: UUID) -> dict[str, bool]:
        user = await admin(request, space_id)
        return await service.settings(
            space_id, user, "talking_avatar_key", talking_avatar is not None
        )

    @router.put("/talking-avatar/key")
    async def save_talking(
        request: Request, space_id: UUID, body: AvatarKeyRequest
    ) -> dict[str, bool]:
        user = await admin(request, space_id)
        if talking_avatar is None:
            raise Problem(400, _UNAVAILABLE)
        key = _key(body.apiKey.get_secret_value(), "Talking Avatar")
        problem = await talking_avatar.check_key(key)
        if problem is not None:
            raise Problem(400, problem)
        await service.save(
            space_id,
            user,
            "talking_avatar_key",
            key,
            "talking_avatar",
        )
        return {"available": True, "connected": True}

    @router.delete("/talking-avatar/key")
    async def delete_talking(request: Request, space_id: UUID) -> dict[str, bool]:
        user = await admin(request, space_id)
        await service.disconnect(space_id, user, "talking_avatar_key", "talking_avatar")
        return {
            "available": service.available and talking_avatar is not None,
            "connected": False,
        }

    return router


class AvatarConnections:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy

    @property
    def available(self) -> bool:
        return self._policy.enabled("AllowLiveAvatars")

    def _scope(self, space: UUID, user: UUID) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space, user))

    async def settings(
        self, space: UUID, user: UUID, kind: str, provider_available: bool
    ) -> dict[str, bool]:
        available = self.available and provider_available
        if not available:
            return {"available": False, "connected": False}
        async with self._scope(space, user).begin() as work:
            connected = bool(
                await work.connection.fetchval(
                    "SELECT true FROM secrets WHERE kind=$1 AND audience_user_id=$2", kind, _SHARED
                )
            )
        return {"available": True, "connected": connected}

    async def save(self, space: UUID, user: UUID, kind: str, key: str, provider: str) -> None:
        if not self.available:
            raise Problem(400, _UNAVAILABLE)
        async with self._scope(space, user).begin() as work:
            await work.connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,$2))", kind, 0x564F494345
            )
            existing = await work.connection.fetchrow(
                "SELECT id FROM secrets WHERE kind=$1 AND audience_user_id=$2", kind, _SHARED
            )
            if existing:
                ciphertext = self._vault.seal(space, existing["id"], _SHARED, kind, key)
                await work.connection.execute(
                    "UPDATE secrets SET ciphertext=$2 WHERE id=$1", existing["id"], ciphertext
                )
                action = "key_replaced"
            else:
                await self._vault.store(work, space, user, kind, key)
                action = "connected"
            await _audit(work, space, user, f"{provider}.{action}")
            await work.commit()

    async def disconnect(self, space: UUID, user: UUID, kind: str, provider: str) -> None:
        async with self._scope(space, user).begin() as work:
            await work.connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,$2))", kind, 0x564F494345
            )
            removed = await work.connection.fetchval(
                "DELETE FROM secrets WHERE kind=$1 AND audience_user_id=$2 RETURNING true",
                kind,
                _SHARED,
            )
            if removed:
                await _audit(work, space, user, f"{provider}.disconnected")
            await work.commit()

    async def reveal(self, space: UUID, user: UUID, kind: str) -> str | None:
        async with self._scope(space, user).begin() as work:
            secret = await work.connection.fetchval(
                "SELECT id FROM secrets WHERE kind=$1 AND audience_user_id=$2", kind, _SHARED
            )
            return None if secret is None else await self._vault.reveal(work, space, secret, kind)


def _key(value: str, provider: str) -> str:
    key = value.strip()
    if not key or len(key) > 1_024 or any(not "!" <= character <= "~" for character in key):
        raise Problem(400, f"Paste a {provider} API key.")
    return key


async def _audit(work: TenantWork, space: UUID, user: UUID, action: str) -> None:
    await work.connection.execute(
        """INSERT INTO audit_log
        (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,$4,'space',$2,'{}')""",
        uuid4(),
        space,
        user,
        action,
    )
