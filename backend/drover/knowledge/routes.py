"""A space's knowledge bases. Every member reads, searches, edits, undoes and exports pages; owners
and admins make shared bases, choose which bots may use them, and remove one."""

import asyncio
import tempfile
from collections.abc import AsyncIterator
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse

from drover import audit
from drover.accounts.preferences import units
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.ids import uuid7
from drover.knowledge import bases, exchange, views
from drover.knowledge.contracts import (
    ApproveKnowledgePage,
    BaseBot,
    ChangedPage,
    ChangeKnowledgePage,
    CreateKnowledgePage,
    KnowledgeBase,
    KnowledgeBases,
    KnowledgeGraph,
    KnowledgePage,
    PageChangeDetail,
    PageFound,
    PageHistory,
    PageListed,
    SaveKnowledgeBase,
    SearchKnowledge,
)
from drover.knowledge.pages import Author, Editor, Page, editing
from drover.memory.service import flatten
from drover.policy import Policy

_MAX_NAME = 100
_IN_MEMORY = 4 * 1024 * 1024
_CHUNK = 64 * 1024


def knowledge_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, files: FileSettings
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def access(
        request: Request, space: UUID, *, admin: bool = False
    ) -> tuple[UUID, TenantScope]:
        who, role = await auth.require_member(request, space)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return who.user_id, TenantScope(pool.raw_pool, TenantContext(space, who.user_id))

    @router.get("/knowledge")
    async def all_bases(request: Request, space_id: UUID) -> KnowledgeBases:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.all_bases(work, space_id, policy)

    @router.post("/knowledge", status_code=201)
    async def create_base(
        request: Request, response: Response, space_id: UUID, body: SaveKnowledgeBase
    ) -> KnowledgeBase:
        user, scope = await access(request, space_id, admin=True)
        base = uuid7()
        async with scope.begin() as work:
            await _save_base(work, space_id, user, base, body, None)
            made = await views.one_base(work, space_id, base)
            await work.commit()
        response.headers["location"] = f"/api/spaces/{space_id}/knowledge/{base}"
        return made

    @router.post("/bots/{bot_id:uuid}/knowledge")
    async def own_base(request: Request, space_id: UUID, bot_id: UUID) -> KnowledgeBase:
        """The bot's own base, made when a person writes in it before the bot does."""
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            if not await work.connection.fetchval(
                "SELECT true FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed'",
                bot_id,
            ):
                raise Problem(404)
            found = await views.one_base(work, space_id, await bases.own(work, space_id, bot_id))
            await work.commit()
            return found

    @router.put("/knowledge/{base_id:uuid}")
    async def change_base(
        request: Request, space_id: UUID, base_id: UUID, body: SaveKnowledgeBase
    ) -> KnowledgeBase:
        user, scope = await access(request, space_id, admin=True)
        async with scope.begin() as work:
            before = await _locked(work, space_id, base_id)
            await _save_base(work, space_id, user, base_id, body, before)
            changed = await views.one_base(work, space_id, base_id)
            await work.commit()
            return changed

    @router.delete("/knowledge/{base_id:uuid}", status_code=204)
    async def remove_base(request: Request, space_id: UUID, base_id: UUID) -> None:
        user, scope = await access(request, space_id, admin=True)
        async with scope.begin() as work:
            before = await _locked(work, space_id, base_id)
            await work.connection.execute(
                "DELETE FROM knowledge_bases WHERE space_id=$1 AND id=$2", space_id, base_id
            )
            await audit.record(
                work.connection,
                space_id,
                user,
                "knowledge_base.removed",
                "knowledge_base",
                base_id,
                before=_audited(before),
            )
            await work.commit()

    @router.get("/knowledge/{base_id:uuid}/pages")
    async def pages(request: Request, space_id: UUID, base_id: UUID) -> list[PageListed]:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.pages(work, space_id, base_id)

    @router.get("/knowledge/{base_id:uuid}/pages/{page_id:uuid}")
    async def page(request: Request, space_id: UUID, base_id: UUID, page_id: UUID) -> KnowledgePage:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.page(work, space_id, base_id, page_id)

    async def answer(work: TenantWork, editor: Editor, page: Page | None) -> ChangedPage:
        """What the change made, read in the transaction that made it, which is then kept."""
        shown = await views.page(work, editor.space, editor.base, page.id) if page else None
        await work.commit()
        return ChangedPage(page=shown, changeId=editor.change)

    @router.post("/knowledge/{base_id:uuid}/pages", status_code=201)
    async def create_page(
        request: Request, space_id: UUID, base_id: UUID, body: CreateKnowledgePage
    ) -> ChangedPage:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            async with editing(work, space_id, base_id, Author(user=user), policy) as editor:
                made = await editor.write(None, body.path, body.title, body.text)
            return await answer(work, editor, made)

    @router.put("/knowledge/{base_id:uuid}/pages/{page_id:uuid}")
    async def change_page(
        request: Request, space_id: UUID, base_id: UUID, page_id: UUID, body: ChangeKnowledgePage
    ) -> ChangedPage:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            async with editing(work, space_id, base_id, Author(user=user), policy) as editor:
                old = await editor.page(page_id, body.expectedUpdatedAt)
                changed = await editor.write(old, body.path, body.title, body.text)
            return await answer(work, editor, changed)

    @router.post("/knowledge/{base_id:uuid}/pages/{page_id:uuid}/approve")
    async def approve_page(
        request: Request, space_id: UUID, base_id: UUID, page_id: UUID, body: ApproveKnowledgePage
    ) -> ChangedPage:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            async with editing(work, space_id, base_id, Author(user=user), policy) as editor:
                old = await editor.page(page_id, body.expectedUpdatedAt)
                approved = await editor.approve(old)
            return await answer(work, editor, approved)

    @router.delete("/knowledge/{base_id:uuid}/pages/{page_id:uuid}")
    async def remove_page(
        request: Request, space_id: UUID, base_id: UUID, page_id: UUID
    ) -> ChangedPage:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            async with editing(work, space_id, base_id, Author(user=user), policy) as editor:
                await editor.remove(await editor.page(page_id))
            return await answer(work, editor, None)

    @router.get("/knowledge/{base_id:uuid}/changes")
    async def history(
        request: Request,
        space_id: UUID,
        base_id: UUID,
        page: UUID | None = None,
        before: int | None = Query(None, ge=1, lt=1 << 63),
    ) -> PageHistory:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.history(work, space_id, base_id, page, before)

    @router.get("/knowledge/{base_id:uuid}/changes/{change_id:uuid}")
    async def one_change(
        request: Request, space_id: UUID, base_id: UUID, change_id: UUID
    ) -> PageChangeDetail:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.change(work, space_id, base_id, change_id)

    @router.post("/knowledge/{base_id:uuid}/changes/{change_id:uuid}/undo")
    async def undo(request: Request, space_id: UUID, base_id: UUID, change_id: UUID) -> ChangedPage:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            async with editing(work, space_id, base_id, Author(user=user), policy) as editor:
                back = await editor.undo(change_id)
            return await answer(work, editor, back)

    @router.post("/knowledge/{base_id:uuid}/search")
    async def find(
        request: Request, space_id: UUID, base_id: UUID, body: SearchKnowledge
    ) -> list[PageFound]:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.find(work, space_id, base_id, body.query)

    @router.get("/knowledge/{base_id:uuid}/graph")
    async def graph(request: Request, space_id: UUID, base_id: UUID) -> KnowledgeGraph:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await views.graph(work, space_id, base_id)

    @router.get("/knowledge/{base_id:uuid}/export", response_class=Response)
    async def export(request: Request, space_id: UUID, base_id: UUID) -> StreamingResponse:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            await views.exists(work, space_id, base_id)

        async def archive() -> AsyncIterator[bytes]:
            with tempfile.SpooledTemporaryFile(max_size=_IN_MEMORY) as packed:
                # The scope closes before a byte is sent.
                async with scope.begin() as work:
                    await exchange.pack(work, space_id, base_id, packed)
                packed.seek(0)
                while chunk := packed.read(_CHUNK):
                    yield chunk

        return StreamingResponse(
            archive(),
            media_type="application/zip",
            headers={"content-disposition": 'attachment; filename="knowledge.zip"'},
        )

    async def package(request: Request) -> exchange.Package:
        # drover.http ends a body here that is larger than the largest file.
        content = await request.body()
        return await asyncio.to_thread(exchange.read, content, files.max_file_bytes, policy)

    @router.post("/knowledge/{base_id:uuid}/import-file/review")
    async def review_import(
        request: Request, space_id: UUID, base_id: UUID
    ) -> exchange.ImportReview:
        _, scope = await access(request, space_id)
        found = await package(request)
        async with scope.begin() as work:
            await views.exists(work, space_id, base_id)
            return await exchange.review(work, space_id, base_id, policy, found)

    @router.post("/knowledge/{base_id:uuid}/import-file")
    async def import_file(
        request: Request, space_id: UUID, base_id: UUID, reviewed: str, replace: bool = False
    ) -> exchange.Imported:
        user, scope = await access(request, space_id)
        found = await package(request)
        async with scope.begin() as work:
            kept = await exchange.keep(
                work, space_id, base_id, user, policy, found, reviewed, replace=replace
            )
            await work.commit()
            return kept

    return router


async def _locked(work: TenantWork, space: UUID, base: UUID) -> KnowledgeBase:
    if not await work.connection.fetchval(
        "SELECT true FROM knowledge_bases WHERE space_id=$1 AND id=$2 FOR UPDATE", space, base
    ):
        raise Problem(404)
    return await views.one_base(work, space, base)


async def _save_base(
    work: TenantWork,
    space: UUID,
    user: UUID,
    base: UUID,
    body: SaveKnowledgeBase,
    before: KnowledgeBase | None,
) -> None:
    db = work.connection
    if before is None or before.botId is None:
        name = flatten(body.name or "")
        if not name or units(name) > _MAX_NAME:
            raise Problem(400, f"Give the knowledge base a name of up to {_MAX_NAME} characters.")
        try:
            async with db.transaction():
                await db.execute(
                    """INSERT INTO knowledge_bases(space_id,id,name) VALUES($1,$2,$3)
                       ON CONFLICT (space_id,id) DO UPDATE SET name=excluded.name""",
                    space,
                    base,
                    name,
                )
        except asyncpg.UniqueViolationError:
            raise Problem(409, "There is already a knowledge base with this name.") from None
    given = {bot.botId: bot.canWrite for bot in body.bots}
    if len(given) != await db.fetchval(
        "SELECT count(*) FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[]) AND status<>'removed'",
        list(given),
    ):
        raise Problem(400, "Choose bots that are still in this space.")
    await bases.share(work, space, base, list(given.items()))
    after = await views.one_base(work, space, base)
    await audit.record(
        db,
        space,
        user,
        "knowledge_base.updated" if before else "knowledge_base.created",
        "knowledge_base",
        base,
        before=_audited(before) if before else None,
        after=_audited(after),
    )


def _audited(base: KnowledgeBase) -> dict[str, object]:
    return {"name": base.name, "bots": [_bot(bot) for bot in base.bots]}


def _bot(bot: BaseBot) -> dict[str, object]:
    return {"id": str(bot.botId), "can_write": bot.canWrite}
