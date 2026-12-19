"""Admin-only bot appearance uploads, generation and cleanup."""

import base64
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt

from drover.accounts.routes import Authentication
from drover.bots.pictures import clean_picture, remove
from drover.data import DatabasePool
from drover.files.routes import _upload_result
from drover.files.service import Files
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.models.discovery import provider_config
from drover.policy import Policy
from drover.providers import ProviderError
from drover.providers.images import PROVIDERS, generate
from drover.spaces import require_space
from drover.vault import Vault


class Generation(BaseModel):
    description: str
    count: StrictInt
    connectionId: UUID | None = None
    model: str | None = None
    transparentBackground: StrictBool | None = None


class Choice(BaseModel):
    connectionId: UUID
    model: str
    displayName: str
    connectionName: str
    keepsPicture: bool


class Offer(BaseModel):
    generationAllowed: bool
    hasImageModel: bool
    maxOptions: int
    maxFileBytes: int
    imageModels: list[Choice]
    providers: list[dict[str, str]]


async def offer(files: Files, bot: UUID, policy: Policy) -> Offer:
    allowed = policy.enabled("AllowImageGeneration")
    maximum = policy.values["MaxGeneratedLookOptions"]
    cap = 2147483647 if maximum == "No limit" else int(maximum)
    choices = []
    async with files.scope.begin() as work:
        context = await work.connection.fetchrow(
            """SELECT b.model_connection_id,s.settings->>'max_generated_look_options' AS maximum
            FROM bots b JOIN spaces s ON s.id=b.space_id WHERE b.id=$1""",
            bot,
        )
        if not context:
            raise Problem(404)
        if context["maximum"]:
            cap = min(cap, int(context["maximum"]))
        if allowed:
            rows = await work.connection.fetch(
                """SELECT c.id,c.kind,c.name,m.model,m.display_name
                FROM model_connections c JOIN model_catalog m ON m.model_connection_id=c.id
                WHERE c.status<>'disabled' AND m.state='available' AND
                coalesce(m.operator_capabilities->>'image_generation',m.capabilities->>'image_generation')='true'
                ORDER BY (c.id=$1) DESC,c.name,m.model""",
                context["model_connection_id"],
            )
            choices = [
                Choice(
                    connectionId=r["id"],
                    model=r["model"],
                    displayName=r["display_name"] or r["model"],
                    connectionName=r["name"],
                    keepsPicture=r["kind"] == "gemini"
                    or (r["kind"] == "openai" and r["model"].lower().startswith("gpt-image-")),
                )
                for r in rows
                if r["kind"] in PROVIDERS and policy.offers(r["kind"])
            ]
    providers = [
        {"kind": k, "displayName": v} for k, v in PROVIDERS.items() if allowed and policy.offers(k)
    ]
    if allowed and policy.offers("openai_compatible"):
        providers.append({"kind": "xai", "displayName": "xAI"})
    return Offer(
        generationAllowed=allowed,
        hasImageModel=bool(choices),
        maxOptions=cap,
        maxFileBytes=files.settings.max_file_bytes,
        imageModels=choices,
        providers=providers,
    )


def look_routes(
    auth: Authentication,
    pool: DatabasePool,
    settings: FileSettings,
    policy: Policy,
    vault: Vault | None,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/look")

    async def access(request: Request, space: UUID) -> Files:
        identity = await auth.require(request)
        if await require_space(pool, identity, space) not in {"admin", "owner"}:
            raise Problem(403)
        return Files(pool, settings, space, identity.user_id)

    @router.get("/options")
    async def options(request: Request, space_id: UUID, bot_id: UUID) -> Offer:
        return await offer(await access(request, space_id), bot_id, policy)

    @router.post("/generate")
    async def pictures(
        request: Request, space_id: UUID, bot_id: UUID, body: Generation
    ) -> dict[str, object]:
        files = await access(request, space_id)
        current = await offer(files, bot_id, policy)
        prompt = body.description.strip()
        if (
            not current.generationAllowed
            or not 1 <= body.count <= current.maxOptions
            or not 1 <= len(prompt) <= 1500
        ):
            raise Problem(
                400, "Check the picture description, option count and image generation policy."
            )
        selected = next(
            (
                m
                for m in current.imageModels
                if (not body.connectionId or m.connectionId == body.connectionId)
                and (not body.model or m.model == body.model)
            ),
            None,
        )
        if not selected:
            raise Problem(400, "Choose an available image model.")
        result = []
        for index in range(body.count):
            try:
                async with files.scope.begin() as work:
                    row = await work.connection.fetchrow(
                        "SELECT * FROM model_connections WHERE id=$1", selected.connectionId
                    )
                    if not row:
                        raise Problem(400, "The selected image connection is unavailable.")
                    config = await provider_config(
                        work, space_id, row, vault, selected.model, policy
                    )
                raw = await generate(
                    config,
                    "Draw one square bot portrait, centered, without labels or text. " + prompt,
                    bool(body.transparentBackground),
                    settings.max_file_bytes,
                )
            except ProviderError:
                raise Problem(400, "The image provider could not generate a picture.") from None
            clean = await clean_picture(raw, settings.max_file_bytes)
            if not clean:
                raise Problem(400, "The generated picture could not be read.")
            result.append(
                {
                    "name": f"Option {index + 1} of {body.count}",
                    "mediaType": "image/png",
                    "data": base64.b64encode(clean).decode("ascii"),
                    "note": None,
                }
            )
        return {"options": result}

    @router.post("/picture", status_code=201, response_model=None)
    async def upload(
        request: Request, response: Response, space_id: UUID, bot_id: UUID
    ) -> dict[str, object | None] | Response:
        files = await access(request, space_id)
        async with files.scope.begin() as work:
            if not await work.connection.fetchval("SELECT true FROM bots WHERE id=$1", bot_id):
                raise Problem(404)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > settings.max_file_bytes:
                raise Problem(413)
            raw.extend(chunk)
        clean = await clean_picture(bytes(raw), settings.max_file_bytes)
        if not clean:
            return JSONResponse(
                {
                    "status": 422,
                    "title": "Choose a PNG, JPEG, or WebP picture that can be read.",
                    "refusal": "invalid_picture",
                },
                status_code=422,
                media_type="application/problem+json",
            )
        uploaded = await files.upload_picture(bot_id, clean)
        return _upload_result(uploaded.file, uploaded.problem, response, space_id, settings)

    @router.post("/sheet")
    @router.post("/animation")
    @router.get("/animation/job")
    @router.post("/animation/job/accept")
    async def retired(request: Request, space_id: UUID, bot_id: UUID) -> Response:
        await access(request, space_id)
        raise Problem(
            410, "Sprite animation has been retired. Live avatars are configured on the server."
        )

    @router.delete("/files/{file_id:uuid}")
    async def unkept(request: Request, space_id: UUID, bot_id: UUID, file_id: UUID) -> Response:
        ok = await remove(await access(request, space_id), bot_id, file=file_id)
        return Response(status_code=204 if ok else 404)

    @router.delete("")
    @router.delete("/animation")
    @router.delete("/animation/job")
    async def delete(request: Request, space_id: UUID, bot_id: UUID) -> Response:
        path = request.url.path.rstrip("/")
        ok = await remove(
            await access(request, space_id),
            bot_id,
            sheet=path.endswith("/animation"),
            job=path.endswith("/job"),
        )
        return Response(status_code=204 if ok else 404)

    return router
