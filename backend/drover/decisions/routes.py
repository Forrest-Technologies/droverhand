"""Decision settings are visible to members. Only admins may change or test them."""

from uuid import UUID

from fastapi import APIRouter, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.decisions.service import Decisions, Key, Setup
from drover.http import Problem
from drover.policy import Policy
from drover.spaces import require_space
from drover.vault import Vault


def decision_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, vault: Vault | None
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/decision-model")

    async def service(request: Request, space: UUID, *, write: bool = True) -> Decisions:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space)
        if write and role not in {"owner", "admin"}:
            raise Problem(403)
        return Decisions(pool, policy, vault, space, identity.user_id)

    @router.get("")
    async def read(request: Request, space_id: UUID) -> dict[str, object]:
        return await (await service(request, space_id, write=False)).state()

    @router.put("")
    async def update(request: Request, space_id: UUID, body: Setup) -> dict[str, object]:
        return await (await service(request, space_id)).change(body)

    @router.put("/key")
    async def replace(request: Request, space_id: UUID, body: Key) -> dict[str, object]:
        return await (await service(request, space_id)).change(body)

    @router.post("/test")
    async def test(request: Request, space_id: UUID) -> dict[str, object]:
        return await (await service(request, space_id)).test()

    @router.delete("", status_code=204)
    async def disconnect(request: Request, space_id: UUID) -> None:
        await (await service(request, space_id)).change(None)

    return router
