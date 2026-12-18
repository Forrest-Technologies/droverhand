"""HTTP routes for private model-provider sign-ins."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.providers import ProviderError
from drover.signins.service import ModelSignIns
from drover.spaces import require_space
from drover.vault import Vault


class StartSignIn(BaseModel):
    model_config = ConfigDict(strict=True)
    kind: str
    redirectUri: str | None = None


class FinishSignIn(BaseModel):
    model_config = ConfigDict(strict=True)
    query: str = ""


def signin_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault | None,
    policy: Policy,
) -> APIRouter:
    router = APIRouter(prefix="/api")
    if vault is None:
        service = None
    else:
        service = ModelSignIns(pool, vault, policy)
    root = "/spaces/{space_id:uuid}/model-connections"

    async def access(request: Request, space_id: UUID) -> UUID:
        identity = await auth.require(request)
        await require_space(pool, identity, space_id)
        return identity.user_id

    def available() -> ModelSignIns:
        if service is None:
            raise Problem(503, "Secret storage is unavailable.")
        return service

    @router.post(root + "/sign-in")
    async def begin(
        request: Request,
        space_id: UUID,
        body: StartSignIn,
    ) -> dict[str, object]:
        user = await access(request, space_id)
        try:
            started = await available().begin(space_id, user, body.kind, body.redirectUri)
        except ProviderError as failure:
            raise Problem(400, str(failure)) from failure
        return {
            "attemptId": started.attempt_id,
            "address": started.address,
            "wait": started.wait,
            "code": started.code,
        }

    @router.post(root + "/sign-in/{attempt_id:uuid}/finish")
    async def finish(
        request: Request,
        space_id: UUID,
        attempt_id: UUID,
        body: FinishSignIn,
    ) -> dict[str, object]:
        if len(body.query) > 16 * 1024:
            raise Problem(400, "That return is too long to be a sign-in's.")
        result = await available().finish(
            space_id,
            await access(request, space_id),
            attempt_id,
            body.query,
        )
        if result is None:
            raise Problem(404)
        if result.state != "done":
            raise Problem(400, result.problem or "Sign-in was cancelled.")
        return {"state": result.state, "connectionId": result.connection_id}

    @router.get(root + "/sign-in/{attempt_id:uuid}")
    async def read(
        request: Request,
        space_id: UUID,
        attempt_id: UUID,
    ) -> dict[str, object]:
        result = available().read(
            space_id,
            await access(request, space_id),
            attempt_id,
        )
        if result is None:
            raise Problem(404)
        return {
            "state": result.state,
            "connectionId": result.connection_id,
            "problem": result.problem,
        }

    @router.delete(root + "/sign-in/{attempt_id:uuid}", status_code=204)
    async def cancel(
        request: Request,
        space_id: UUID,
        attempt_id: UUID,
    ) -> Response:
        if not available().cancel(
            space_id,
            await access(request, space_id),
            attempt_id,
        ):
            raise Problem(404)
        return Response(status_code=204)

    @router.delete(root + "/{connection_id:uuid}/sign-in", status_code=204)
    async def sign_out(
        request: Request,
        space_id: UUID,
        connection_id: UUID,
    ) -> Response:
        if not await available().sign_out(
            space_id,
            await access(request, space_id),
            connection_id,
        ):
            raise Problem(404)
        return Response(status_code=204)

    return router
