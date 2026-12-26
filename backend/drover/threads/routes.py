"""Space-bound conversation routes."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.http import Problem
from drover.policy import Policy
from drover.schedules.initiative import device_zone
from drover.threads.cards import Answer
from drover.threads.contracts import SideChatPage, ThreadSummary
from drover.threads.deletion import delete_side_chat
from drover.threads.idempotency import read_request_key, send_payload_hash
from drover.threads.outreach import Dismiss, Feedback, respond
from drover.threads.parts import MAX_REFERENCES, Quote, Reference
from drover.threads.recent_searches import (
    RECENT_SHOWN,
    RecentSearch,
    RecordRecentSearch,
    clear,
    delete_one,
    list_recent,
    record,
)
from drover.threads.search import Search, search
from drover.threads.search_limits import SearchLimiter
from drover.threads.service import Threads


class CreateThread(BaseModel):
    title: str | None = Field(None, max_length=500)
    projectId: UUID | None = None


class SendMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    whenBusy: str | None = None
    fileIds: list[UUID] | None = None
    answer: Answer | None = None
    references: list[Reference] | None = Field(None, max_length=MAX_REFERENCES)
    quote: Quote | None = None


def thread_routes(
    auth: Authentication, pool: DatabasePool, settings: FileSettings, policy: Policy
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def service(request: Request, space_id: UUID) -> Threads:
        identity, _ = await auth.require_member(request, space_id)
        return Threads(pool, space_id, identity.user_id)

    outreach_path = "/threads/{thread_id:uuid}/messages/{message_id:uuid}/outreach"

    @router.put(outreach_path + "/feedback")
    async def feedback(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID, body: Feedback
    ) -> dict[str, object]:
        return await respond(await service(request, space_id), thread_id, message_id, body)

    @router.post(outreach_path + "/dismiss")
    async def dismiss(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID, body: Dismiss
    ) -> dict[str, object]:
        return await respond(await service(request, space_id), thread_id, message_id, body)

    limiter = SearchLimiter()

    @router.post("/threads/search")
    async def find(request: Request, space_id: UUID, body: Search) -> dict[str, object]:
        return await search(await service(request, space_id), body, policy, limiter)

    @router.get("/searches/recent", response_model=list[RecentSearch])
    async def recent_searches(
        request: Request, space_id: UUID, limit: int = RECENT_SHOWN
    ) -> list[dict[str, object]]:
        return await list_recent(await service(request, space_id), policy, limit)

    @router.post("/searches/recent", response_model=RecentSearch)
    async def record_recent_search(
        request: Request, space_id: UUID, body: RecordRecentSearch
    ) -> dict[str, object]:
        return await record(await service(request, space_id), policy, body)

    @router.delete("/searches/recent/{search_id:uuid}")
    async def delete_recent_search(request: Request, space_id: UUID, search_id: UUID) -> Response:
        await delete_one(await service(request, space_id), search_id)
        return Response(status_code=204)

    @router.delete("/searches/recent")
    async def clear_recent_searches(request: Request, space_id: UUID) -> Response:
        await clear(await service(request, space_id))
        return Response(status_code=204)

    @router.get("/threads")
    async def owned(request: Request, space_id: UUID) -> list[dict[str, object]]:
        return await (await service(request, space_id)).list_threads()

    @router.get("/bots/{bot_id:uuid}/threads")
    async def by_bot(request: Request, space_id: UUID, bot_id: UUID) -> list[dict[str, object]]:
        return await (await service(request, space_id)).list_threads(bot=bot_id)

    @router.post("/chats", status_code=201, response_model=ThreadSummary)
    async def new_chat(request: Request, space_id: UUID) -> dict[str, object]:
        return await (await service(request, space_id)).create(None, main=False)

    @router.get("/chats", response_model=SideChatPage)
    async def chats(
        request: Request,
        space_id: UUID,
        beforeActivityAt: datetime | None = None,
        beforeId: UUID | None = None,
    ) -> dict[str, object]:
        return await page(request, space_id, None, beforeActivityAt, beforeId)

    @router.get("/bots/{bot_id:uuid}/side-chats")
    async def side_chats(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        beforeActivityAt: datetime | None = None,
        beforeId: UUID | None = None,
    ) -> dict[str, object]:
        return await page(request, space_id, bot_id, beforeActivityAt, beforeId)

    async def page(
        request: Request,
        space_id: UUID,
        bot_id: UUID | None,
        beforeActivityAt: datetime | None,
        beforeId: UUID | None,
    ) -> dict[str, object]:
        threads = await service(request, space_id)
        if (beforeActivityAt is None) != (beforeId is None) or (
            beforeActivityAt and not beforeActivityAt.tzinfo
        ):
            raise Problem(400, "A side chat page cursor needs both its activity time and id.")
        return await threads.side_chats(bot_id, beforeActivityAt, beforeId)

    @router.post("/threads/{thread_id:uuid}/messages/{message_id:uuid}/steer")
    async def steer(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID, runId: UUID
    ) -> dict[str, object]:
        return await (await service(request, space_id)).steer(thread_id, message_id, runId)

    @router.delete("/threads/{thread_id:uuid}", status_code=204)
    async def delete(
        request: Request, space_id: UUID, thread_id: UUID, onlyIfEmpty: bool = False
    ) -> None:
        await delete_side_chat(
            await service(request, space_id), thread_id, settings, policy, only_if_empty=onlyIfEmpty
        )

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
        threads = await service(request, space_id)
        params = body or CreateThread(title=None)
        view = await threads.create(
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
        key = read_request_key(request)
        text = body.text or ""
        steer = body.whenBusy != "queue"
        files = body.fileIds or []
        refs = body.references or []
        run, view = await threads.send(
            thread_id,
            text,
            steer,
            policy=policy,
            settings=settings,
            files=files,
            quote=body.quote,
            answer=body.answer,
            refs=refs,
            request_key=key,
            time_zone=device_zone(request.headers.get("time-zone")),
            payload_hash=None
            if key is None
            else send_payload_hash(text, steer, files, body.quote, body.answer, refs),
        )
        response.headers["location"] = f"/api/spaces/{space_id}/runs/{run}"
        return view

    return router
