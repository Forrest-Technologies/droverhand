"""Admin-only sandbox controls with no provider identifiers in responses."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, Response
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
from drover.sandboxes.holds import HOLDS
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
    @asynccontextmanager
    async def held_buttons(app: FastAPI) -> AsyncIterator[None]:
        del app
        HOLDS.reopen()
        try:
            yield
        finally:
            # While a release can still reach the database and the provider.
            await HOLDS.stop()

    router = APIRouter(
        prefix="/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/sandbox", lifespan=held_buttons
    )

    # Bound work per API instance. Reserve a separate lane for releases so
    # a burst of moves cannot consume every slot needed to lift a button.
    in_flight: dict[tuple[UUID, bool], int] = {}

    async def runtime(request: Request, space: UUID) -> SandboxRuntime:
        identity = await auth.require(request)
        if await require_space(pool, identity, space) not in {"owner", "admin"}:
            raise Problem(403)
        return SandboxRuntime(pool, vault, provider, policy, space, identity.user_id)

    async def member_runtime(request: Request, space: UUID) -> SandboxRuntime:
        identity = await auth.require(request)
        await require_space(pool, identity, space)
        return SandboxRuntime(pool, vault, provider, policy, space, identity.user_id)

    async def answer(operation: object) -> object:
        try:
            return await operation  # type: ignore[misc]
        except SandboxRefusal as error:
            raise _problem(error) from error

    @router.get("/options")
    async def options(request: Request, space_id: UUID, bot_id: UUID) -> dict[str, object]:
        del bot_id
        await runtime(request, space_id)
        capabilities = provider.capabilities if provider else None
        networks = [
            network
            for network in ("off", "allowlist", "open")
            if (capabilities is None or network in capabilities.networks)
            and (network != "open" or policy.enabled("AllowOpenSandboxNetwork"))
        ]
        max_cpu = _limit_or_none(policy.values["MaxSandboxCpu"])
        max_memory = _limit_or_none(policy.values["MaxSandboxMemoryMb"])
        sizes = []
        if capabilities and (capabilities.cpu_at_create or capabilities.memory_at_create):
            for name, label, cpu, memory in (
                ("small", "Small", 1, 1024),
                ("standard", "Standard", 2, 2048),
                ("large", "Large", 4, 8192),
            ):
                if (max_cpu is None or cpu <= max_cpu) and (
                    max_memory is None or memory <= max_memory
                ):
                    parts = []
                    if capabilities.cpu_at_create:
                        parts.append("1 core" if cpu == 1 else f"{cpu} cores")
                    if capabilities.memory_at_create:
                        parts.append(f"{memory // 1024} GB")
                    sizes.append(
                        {
                            "name": name,
                            "label": f"{label} ({', '.join(parts)})",
                            "cpu": cpu,
                            "memoryMb": memory if capabilities.memory_at_create else None,
                        }
                    )
        return {
            "available": provider is not None,
            "openNetwork": "open" in networks,
            "maxIdleMinutes": policy.limit("MaxSandboxIdleMinutes"),
            "desktop": bool(
                (capabilities is None or capabilities.desktop)
                and policy.enabled("AllowDesktopSandboxes")
            ),
            "networks": networks,
            "pauseKeepsProcesses": (capabilities.pause_keeps_processes if capabilities else True),
            "sizes": sizes,
            "maxCpu": max_cpu,
            "maxMemoryMb": max_memory,
            "customSize": bool(
                capabilities and (capabilities.cpu_at_create or capabilities.memory_at_create)
            ),
        }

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
        identity = await auth.require(request)
        current = SandboxRuntime(pool, vault, provider, policy, space_id, identity.user_id)
        try:
            if await require_space(pool, identity, space_id) not in {"owner", "admin"}:
                raise Problem(403)
        except Problem as refused:
            if refused.status in {403, 404}:
                # The person may no longer use this space's sandboxes: what they hold is let
                # go of now, not when its time runs out.
                await current.release_held_by_person()
            raise
        key = (space_id, body.kind == "up")
        count = in_flight.get(key, 0)
        if count >= 4:
            raise Problem(
                409,
                "Too much input is under way for this space's sandboxes right now, "
                "so this was not sent. Try again soon.",
            )
        in_flight[key] = count + 1
        try:
            await current.input(bot_id, body, operator=True, session=identity.session_id)
        except SandboxRefusal as error:
            if error.status in {403, 404}:
                await current.release_held_by_person()
            raise _problem(error) from error
        finally:
            in_flight[key] -= 1
            if not in_flight[key]:
                del in_flight[key]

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


def _limit_or_none(value: str) -> int | None:
    return None if value == "No limit" else int(value)


def _problem(error: SandboxRefusal) -> Problem:
    # The reference server answers a bot or a secret request that is not here with an empty
    # 404, as it does for a space the person is not in, so the two cannot be told apart.
    return Problem(404) if error.status == 404 else Problem(error.status, str(error))
