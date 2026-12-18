"""Admin-only sandbox controls with no provider identifiers in responses."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from starlette.responses import Response as StarletteResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.sandboxes.contracts import (
    SandboxCommand,
    SandboxInput,
    SecretCardRequest,
    SecretInput,
)
from drover.sandboxes.protocol import SandboxProvider
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.spaces import require_space
from drover.vault import Vault


def sandbox_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    provider: SandboxProvider | None,
    policy: Policy,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/sandbox")

    async def runtime(request: Request, space: UUID) -> SandboxRuntime:
        identity = await auth.require(request)
        if await require_space(pool, identity, space) not in {"owner", "admin"}:
            raise Problem(403, "Owners and admins of this space use its bots' sandboxes.")
        return SandboxRuntime(pool, vault, provider, policy, space, identity.user_id)

    async def member_runtime(request: Request, space: UUID) -> SandboxRuntime:
        identity = await auth.require(request)
        await require_space(pool, identity, space)
        return SandboxRuntime(pool, vault, provider, policy, space, identity.user_id)

    async def answer(operation: object) -> object:
        try:
            return await operation  # type: ignore[misc]
        except SandboxRefusal as error:
            raise Problem(error.status, str(error)) from error

    @router.get("")
    async def status(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).status(bot_id))

    @router.post("/pause")
    async def pause(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).pause(bot_id))

    @router.post("/resume")
    async def resume(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).resume(bot_id))

    @router.post("/restart")
    async def restart(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).restart(bot_id))

    @router.post("/rebuild")
    async def rebuild(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).rebuild(bot_id))

    @router.post("/turn-off")
    async def turn_off(request: Request, space_id: UUID, bot_id: UUID) -> object:
        return await answer((await runtime(request, space_id)).turn_off(bot_id))

    @router.post("/screen", response_model=None)
    async def screen(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        wake: bool = True,
    ) -> Response:
        picture = await answer((await runtime(request, space_id)).screen(bot_id, wake=wake))
        if not hasattr(picture, "png"):
            raise Problem(409)
        return StarletteResponse(
            content=picture.png,
            media_type="image/png",
            headers={"cache-control": "no-store"},
        )

    @router.post("/input", status_code=204)
    async def send_input(
        request: Request, space_id: UUID, bot_id: UUID, body: SandboxInput
    ) -> None:
        await answer((await runtime(request, space_id)).input(bot_id, body))

    @router.post("/commands")
    async def command(
        request: Request, space_id: UUID, bot_id: UUID, body: SandboxCommand
    ) -> object:
        return await answer((await runtime(request, space_id)).run(bot_id, body.command))

    @router.post("/secret-input/card")
    async def secret_card(
        request: Request, space_id: UUID, bot_id: UUID, body: SecretCardRequest
    ) -> object:
        return await answer(
            (await member_runtime(request, space_id)).secret_card(bot_id, body.toolCallId)
        )

    @router.post("/secret-input", status_code=204)
    async def secret_input(
        request: Request, space_id: UUID, bot_id: UUID, body: SecretInput
    ) -> None:
        await answer(
            (await member_runtime(request, space_id)).submit_secret(
                bot_id,
                body.toolCallId,
                body.value.get_secret_value(),
                body.x,
                body.y,
            )
        )

    return router
