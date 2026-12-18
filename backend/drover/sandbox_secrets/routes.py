"""HTTP surface for sandbox secrets with role-separated metadata access."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.sandbox_secrets.contracts import (
    ChangeSandboxSecretBinding,
    ChangeSandboxSecretDescription,
    ChangeSandboxSecretScope,
    CreateSandboxSecret,
    RotateSandboxSecret,
)
from drover.sandbox_secrets.service import SandboxSecrets, SecretRefusal
from drover.spaces import require_space
from drover.vault import Vault


def sandbox_secret_routes(
    auth: Authentication, pool: DatabasePool, vault: Vault, policy: Policy
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    limit = int(policy.values["MaxSandboxSecretsPerSpace"])

    async def service(request: Request, space: UUID, *, admin: bool) -> SandboxSecrets:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return SandboxSecrets(pool, vault, space, identity.user_id, max_secrets=limit)

    async def answer(change: object | None) -> object:
        if change is None:
            raise Problem(404)
        return change

    @router.get("/sandbox-secrets")
    async def list_secrets(request: Request, space_id: UUID) -> list[dict[str, object]]:
        return await (await service(request, space_id, admin=True)).list()

    @router.post("/sandbox-secrets", status_code=201)
    async def create(
        request: Request,
        response: Response,
        space_id: UUID,
        body: CreateSandboxSecret,
    ) -> dict[str, object]:
        try:
            result = await (await service(request, space_id, admin=True)).create(body)
        except SecretRefusal as error:
            raise Problem(400, str(error)) from error
        response.headers["location"] = f"/api/spaces/{space_id}/sandbox-secrets/{result['id']}"
        return result

    @router.put("/sandbox-secrets/{secret_id:uuid}/value")
    async def rotate(
        request: Request,
        space_id: UUID,
        secret_id: UUID,
        body: RotateSandboxSecret,
    ) -> object:
        try:
            return await answer(
                await (await service(request, space_id, admin=True)).rotate(secret_id, body)
            )
        except SecretRefusal as error:
            raise Problem(400, str(error)) from error

    @router.put("/sandbox-secrets/{secret_id:uuid}/scope")
    async def change_scope(
        request: Request,
        space_id: UUID,
        secret_id: UUID,
        body: ChangeSandboxSecretScope,
    ) -> object:
        try:
            return await answer(
                await (await service(request, space_id, admin=True)).change_scope(secret_id, body)
            )
        except SecretRefusal as error:
            raise Problem(400, str(error)) from error

    @router.put("/sandbox-secrets/{secret_id:uuid}/binding")
    async def change_binding(
        request: Request,
        space_id: UUID,
        secret_id: UUID,
        body: ChangeSandboxSecretBinding,
    ) -> object:
        try:
            return await answer(
                await (await service(request, space_id, admin=True)).change_binding(secret_id, body)
            )
        except SecretRefusal as error:
            raise Problem(400, str(error)) from error

    @router.put("/sandbox-secrets/{secret_id:uuid}/description")
    async def change_description(
        request: Request,
        space_id: UUID,
        secret_id: UUID,
        body: ChangeSandboxSecretDescription,
    ) -> object:
        try:
            return await answer(
                await (await service(request, space_id, admin=True)).change_description(
                    secret_id, body
                )
            )
        except SecretRefusal as error:
            raise Problem(400, str(error)) from error

    @router.delete("/sandbox-secrets/{secret_id:uuid}", status_code=204)
    async def delete(request: Request, space_id: UUID, secret_id: UUID) -> None:
        if not await (await service(request, space_id, admin=True)).delete(secret_id):
            raise Problem(404)

    @router.get("/sandbox-secrets/{secret_id:uuid}/history")
    async def history(request: Request, space_id: UUID, secret_id: UUID) -> list[dict[str, object]]:
        found = await (await service(request, space_id, admin=True)).history(secret_id)
        if found is None:
            raise Problem(404)
        return found

    @router.get("/bots/{bot_id:uuid}/sandbox/secrets")
    async def names_for_bot(
        request: Request, space_id: UUID, bot_id: UUID
    ) -> list[dict[str, object]]:
        found = await (await service(request, space_id, admin=False)).names_for_bot(bot_id)
        if found is None:
            raise Problem(404)
        return found

    return router
