"""Space-bound conversation routes."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.spaces import require_space
from drover.threads.service import Threads


class CreateThread(BaseModel):
    title: str | None = Field(None, max_length=500)
    projectId: UUID | None = None


class SendMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    whenBusy: str | None = None
    fileIds: list[UUID] | None = None
    answer: dict[str, object] | None = None
    references: list[dict[str, object]] | None = None
    quote: dict[str, object] | None = None


def thread_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def service(request: Request, space_id: UUID) -> Threads:
        identity = await auth.require(request)
        await require_space(pool, identity, space_id)
        return Threads(pool, space_id, identity.user_id)

    @router.get("/threads")
    async def owned(request: Request, space_id: UUID) -> list[dict[str, object]]:
        return await (await service(request, space_id)).list_threads()

    @router.get("/bots/{bot_id:uuid}/threads")
    async def by_bot(request: Request, space_id: UUID, bot_id: UUID) -> list[dict[str, object]]:
        return await (await service(request, space_id)).list_threads(bot=bot_id)

    @router.get("/threads/{thread_id:uuid}")
    async def get(request: Request, space_id: UUID, thread_id: UUID) -> dict[str, object]:
        rows = await (await service(request, space_id)).list_threads(thread=thread_id)
        if not rows:
            raise Problem(404)
        return rows[0]

    @router.put("/bots/{bot_id:uuid}/main-thread")
    async def main(request: Request, space_id: UUID, bot_id: UUID) -> dict[str, object]:
        return await (await service(request, space_id)).create(bot_id, main=True)

    @router.post("/bots/{bot_id:uuid}/threads", status_code=201)
    async def create(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID,
        body: CreateThread | None = None,
    ) -> dict[str, object]:
        params = body or CreateThread(title=None)
        view = await (await service(request, space_id)).create(
            bot_id, main=False, title=params.title, project=params.projectId
        )
        response.headers["location"] = f"/api/spaces/{space_id}/threads/{view['id']}"
        return view

    @router.get("/threads/{thread_id:uuid}/messages")
    async def messages(
        request: Request, space_id: UUID, thread_id: UUID
    ) -> list[dict[str, object]]:
        return await (await service(request, space_id)).messages(thread_id)

    @router.put("/threads/{thread_id:uuid}/seen", status_code=204)
    async def seen(request: Request, space_id: UUID, thread_id: UUID) -> None:
        await (await service(request, space_id)).seen(thread_id)

    @router.post("/threads/{thread_id:uuid}/messages", status_code=202)
    async def send(
        request: Request, response: Response, space_id: UUID, thread_id: UUID, body: SendMessage
    ) -> dict[str, object]:
        threads = await service(request, space_id)
        if body.whenBusy not in {None, "steer", "queue"}:
            raise Problem(400, "whenBusy is 'steer' or 'queue'.")
        if body.fileIds or body.answer is not None or body.references or body.quote is not None:
            raise Problem(400, "The message contains unsupported parts.")
        run, view = await threads.send(thread_id, body.text or "", body.whenBusy != "queue")
        response.headers["location"] = f"/api/spaces/{space_id}/runs/{run}"
        return view

    return router
