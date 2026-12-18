"""HTTP routes for private model-provider sign-ins."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.models.connections import connection_view
from drover.policy import Policy
from drover.providers import ProviderError
from drover.signins.service import ModelSignIns, SignInProblem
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

    @router.get(
        "/model-sign-in/return/{attempt_id:uuid}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def provider_return(request: Request, attempt_id: UUID) -> HTMLResponse:
        identity = await auth.identify(request)
        outcome = await available().finish_from_return(
            attempt_id,
            request.url.query,
            None if identity is None else identity.user_id,
        )
        if outcome is None:
            raise Problem(404)
        succeeded = outcome.state == "done"
        title = "Signed in" if succeeded else "Sign-in did not finish"
        text = (
            "Signed in. You can close this tab."
            if succeeded
            else "Sign-in did not finish. Close this tab and try again in DroverHand."
        )
        page = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{title}</title></head><body><main><p>{text}</p></main></body></html>"
        )
        return HTMLResponse(
            page,
            status_code=200 if succeeded else 400,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            },
        )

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
        except SignInProblem as failure:
            raise Problem(failure.status, str(failure)) from failure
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
        user = await access(request, space_id)
        result = await available().finish(
            space_id,
            user,
            attempt_id,
            body.query,
        )
        if result is None:
            raise Problem(404)
        if result.state != "done":
            raise Problem(400, result.problem or "Sign-in was cancelled.")
        if result.connection_id is None:
            raise Problem(404)
        summary = await connection_view(pool, space_id, user, result.connection_id)
        if summary is None:
            raise Problem(404)
        return summary

    @router.get(root + "/sign-in/{attempt_id:uuid}")
    async def read(
        request: Request,
        space_id: UUID,
        attempt_id: UUID,
    ) -> dict[str, object]:
        user = await access(request, space_id)
        result = await available().read(
            space_id,
            user,
            attempt_id,
        )
        if result is None:
            raise Problem(404)
        connection = (
            None
            if result.connection_id is None
            else await connection_view(pool, space_id, user, result.connection_id)
        )
        return {
            "state": result.state,
            "connection": connection,
            "problem": result.problem,
        }

    @router.delete(root + "/sign-in/{attempt_id:uuid}", status_code=204)
    async def cancel(
        request: Request,
        space_id: UUID,
        attempt_id: UUID,
    ) -> Response:
        result = available().cancel(
            space_id,
            await access(request, space_id),
            attempt_id,
        )
        if result == "not_found":
            raise Problem(404)
        if result == "ending":
            raise Problem(
                409, "This sign-in already ended or is finishing. Check Models for the result."
            )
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
