"""Pages a person can list, open, keep, refresh, and ask about."""

from uuid import UUID

from fastapi import APIRouter, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.pages.ask import ask_about
from drover.pages.contracts import AskOpened, AskPage, KeepPage, PageDetail, PageListed
from drover.pages.refresh import refresh_page
from drover.pages.store import list_pages, read_page, set_kept
from drover.policy import Policy


def page_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def member(request: Request, space_id: UUID) -> UUID:
        identity, _ = await auth.require_member(request, space_id)
        return identity.user_id

    def scope(space_id: UUID, user: UUID) -> TenantScope:
        return TenantScope(pool.raw_pool, TenantContext(space_id, user))

    @router.get("/pages")
    async def listed(request: Request, space_id: UUID, q: str | None = None) -> list[PageListed]:
        user = await member(request, space_id)
        words = q.strip() if q and q.strip() else None
        if words and len(words) > 200:
            raise Problem(400, "Search with fewer words.")
        async with scope(space_id, user).begin() as work:
            rows = await list_pages(work.connection, words)
        return [PageListed.model_validate(row) for row in rows]

    @router.get("/pages/{page_id:uuid}")
    async def one(
        request: Request, space_id: UUID, page_id: UUID, version: int | None = None
    ) -> PageDetail:
        user = await member(request, space_id)
        async with scope(space_id, user).begin() as work:
            found = await read_page(work.connection, page_id, version)
        if found is None:
            raise Problem(404)
        return _detail(found)

    @router.put("/pages/{page_id:uuid}/kept")
    async def keep(request: Request, space_id: UUID, page_id: UUID, body: KeepPage) -> PageDetail:
        user = await member(request, space_id)
        async with scope(space_id, user).begin() as work:
            if not await set_kept(work.connection, page_id, body.kept):
                raise Problem(404)
            await work.commit()
            found = await read_page(work.connection, page_id)
        if found is None:
            raise Problem(404)
        return _detail(found)

    @router.post("/pages/{page_id:uuid}/refresh")
    async def refresh(request: Request, space_id: UUID, page_id: UUID) -> PageDetail:
        user = await member(request, space_id)
        return _detail(await refresh_page(pool, policy, space_id, user, page_id))

    @router.post("/pages/{page_id:uuid}/ask")
    async def ask(
        request: Request, space_id: UUID, page_id: UUID, body: AskPage | None = None
    ) -> AskOpened:
        user = await member(request, space_id)
        opened = await ask_about(pool, space_id, user, page_id, None if body is None else body.text)
        return AskOpened.model_validate(opened)

    return router


def _detail(found: dict[str, object]) -> PageDetail:
    return PageDetail.model_validate(
        {
            "id": found["id"],
            "title": found["title"],
            "kind": found["kind"],
            "botId": found["botId"],
            "botName": found["botName"],
            "threadId": found["threadId"],
            "version": found["version"],
            "changedAt": found["changedAt"],
            "kept": found["kept"],
            "body": found["body"],
            "refreshNote": found["refreshNote"],
            "versions": found["versions"],
        }
    )
