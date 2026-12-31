from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.bots.contracts import (
    BotDetail,
    BotPin,
    BotSummary,
    BotToolEntry,
    CreateBotRequest,
    CreateFromTemplate,
    CreateFromTemplateResult,
    MoveBotRequest,
    SetBotPin,
    SetToolGrantRequest,
    SetToolGrantsRequest,
    StarterListing,
    StarterPreview,
    ToolGrantChange,
    UpdateBotRequest,
)
from drover.bots.service import Access, BotProblem, Bots
from drover.bots.templates import BotTemplates, listing
from drover.bots.templates import preview as read_template
from drover.bots.transfer import BotFile, FileText, choose, read, show_hidden
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.limits import Limits
from drover.memory.watch import MemoryWatch
from drover.policy import DEFAULT, UNLIMITED, Policy
from drover.sandboxes.protocol import SandboxProvider
from drover.schedules.service import ScheduleProblem


def bot_routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy = DEFAULT,
    files: FileSettings | None = None,
    sandbox: SandboxProvider | None = None,
    memory: MemoryWatch | None = None,
) -> APIRouter:
    root = APIRouter()
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/bots")
    templates = APIRouter(prefix="/api/spaces/{space_id:uuid}/bot-templates")
    bots = Bots(pool, policy, files, sandbox, memory)
    starters = BotTemplates(pool, policy, bots)

    async def access(request: Request, space_id: UUID, *, admin: bool = False) -> Access:
        identity, role = await auth.require_member(request, space_id)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return Access(space_id, identity.user_id)

    @router.get("/{bot_id:uuid}/export")
    async def export(request: Request, space_id: UUID, bot_id: UUID) -> BotFile:
        detail = await bots.detail(await access(request, space_id, admin=True), bot_id)
        if not detail:
            raise Problem(404)
        return BotFile(
            version=1,
            name=detail.name,
            description=detail.descriptionForBots,
            instructions=detail.instructions,
            suggestedModel=detail.model,
        )

    @router.post("/import/preview")
    async def preview(request: Request, space_id: UUID, body: FileText) -> dict[str, object]:
        actor = await access(request, space_id, admin=True)
        file = read(body)
        model = await choose(pool, actor, file)
        instructions, count = show_hidden(file.instructions)
        return {
            "name": file.name,
            "description": file.description,
            "instructions": instructions,
            "hiddenCharacters": count,
            "modelConnection": model[1] if model else None,
            "model": model[2] if model else None,
        }

    @router.post("/import", status_code=201)
    async def add(
        request: Request, space_id: UUID, body: FileText, response: Response
    ) -> BotSummary:
        actor = await access(request, space_id, admin=True)
        file = read(body)
        model = await choose(pool, actor, file)
        if not model:
            raise Problem(
                400, "No model is available for this bot yet. Connect a model, then import this."
            )
        try:
            created = await bots.create(
                actor,
                CreateBotRequest(
                    name=file.name,
                    instructions=file.instructions,
                    modelConnectionId=UUID(model[0]),
                    model=model[2],
                ),
                description=file.description,
                paused=True,
            )
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        response.headers["Location"] = f"/api/spaces/{space_id}/bots/{created.id}"
        return created

    @router.get("/{bot_id:uuid}/limits/options")
    async def options(request: Request, space_id: UUID, bot_id: UUID) -> dict[str, int | None]:
        principal = await access(request, space_id, admin=True)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, principal.user_id)
        ).begin() as work:
            settings = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=$1", space_id
            )
        limits = Limits.resolve(policy, settings or "{}")
        return {
            "maxSteps": None if limits.steps == UNLIMITED else limits.steps,
            "maxTokens": limits.tokens,
            "maxDelegations": limits.delegations,
        }

    @router.get("", response_model=list[BotSummary])
    async def list_bots(request: Request, space_id: UUID) -> list[BotSummary]:
        return await bots.list_bots(await access(request, space_id))

    @router.put("/{bot_id:uuid}/pin")
    async def set_pin(request: Request, space_id: UUID, bot_id: UUID, body: SetBotPin) -> BotPin:
        principal = await access(request, space_id)
        try:
            return await bots.set_pin(principal, bot_id, body.pinned)
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem

    @router.post("", response_model=BotSummary, status_code=201)
    async def create_bot(
        request: Request, space_id: UUID, body: CreateBotRequest, response: Response
    ) -> BotSummary:
        try:
            created = await bots.create(await access(request, space_id, admin=True), body)
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        response.headers["Location"] = f"/api/spaces/{space_id}/bots/{created.id}"
        return created

    @router.get("/{bot_id:uuid}", response_model=BotSummary)
    async def get_bot(request: Request, space_id: UUID, bot_id: UUID) -> BotSummary:
        found = await bots.get(await access(request, space_id), bot_id)
        if found is None:
            raise Problem(404)
        return found

    @router.get("/{bot_id:uuid}/definition", response_model=BotDetail)
    async def get_definition(request: Request, space_id: UUID, bot_id: UUID) -> BotDetail:
        found = await bots.detail(await access(request, space_id, admin=True), bot_id)
        if found is None:
            raise Problem(404)
        return found

    @router.put("/{bot_id:uuid}/definition", response_model=BotDetail)
    async def update_definition(
        request: Request, space_id: UUID, bot_id: UUID, body: UpdateBotRequest
    ) -> BotDetail:
        try:
            found = await bots.update(await access(request, space_id, admin=True), bot_id, body)
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if found is None:
            raise Problem(404)
        return found

    @router.post("/{bot_id:uuid}/pause", response_model=BotDetail)
    async def pause(request: Request, space_id: UUID, bot_id: UUID) -> BotDetail:
        found = await bots.set_status(await access(request, space_id, admin=True), bot_id, "paused")
        if found is None:
            raise Problem(404)
        return found

    @router.post("/{bot_id:uuid}/resume", response_model=BotDetail)
    async def resume(request: Request, space_id: UUID, bot_id: UUID) -> BotDetail:
        found = await bots.set_status(await access(request, space_id, admin=True), bot_id, "active")
        if found is None:
            raise Problem(404)
        return found

    @router.put("/{bot_id:uuid}/parent", response_model=BotDetail)
    async def move(
        request: Request, space_id: UUID, bot_id: UUID, body: MoveBotRequest
    ) -> BotDetail:
        try:
            found = await bots.move(
                await access(request, space_id, admin=True), bot_id, body.parentBotId
            )
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if found is None:
            raise Problem(404)
        return found

    @router.post("/{bot_id:uuid}/duplicate", response_model=BotDetail, status_code=201)
    async def duplicate(
        request: Request, space_id: UUID, bot_id: UUID, response: Response
    ) -> BotDetail:
        try:
            found = await bots.duplicate(await access(request, space_id, admin=True), bot_id)
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if found is None:
            raise Problem(404)
        response.headers["Location"] = f"/api/spaces/{space_id}/bots/{found.id}/definition"
        return found

    @router.delete("/{bot_id:uuid}", status_code=204)
    async def remove(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        beneath: str | None = None,
    ) -> Response:
        if beneath is not None and beneath not in {"remove", "keep"}:
            raise Problem(400, "Choose remove or keep for the bots beneath it.")
        choice: Literal["remove", "keep"] | None = (
            "remove" if beneath == "remove" else "keep" if beneath == "keep" else None
        )
        try:
            removed = await bots.remove(
                await access(request, space_id, admin=True),
                bot_id,
                choice,
            )
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if not removed:
            raise Problem(404)
        return Response(status_code=204)

    @router.get("/{bot_id:uuid}/tools", response_model=list[BotToolEntry])
    async def list_tools(request: Request, space_id: UUID, bot_id: UUID) -> list[BotToolEntry]:
        found = await bots.list_tools(await access(request, space_id, admin=True), bot_id)
        if found is None:
            raise Problem(404)
        return found

    @router.put("/{bot_id:uuid}/tools", response_model=list[BotToolEntry])
    async def set_grants(
        request: Request, space_id: UUID, bot_id: UUID, body: SetToolGrantsRequest
    ) -> list[BotToolEntry]:
        # The role is settled before the body is judged: a member learns nothing from it.
        current = await access(request, space_id, admin=True)
        if not body.grants or len({item.toolId for item in body.grants}) != len(body.grants):
            raise Problem(400, "Name each tool once, and at least one.")
        if any(item.grant is None for item in body.grants):
            raise Problem(400, "Set a tool to off, ask, or allow.")
        try:
            found = await bots.set_grants(current, bot_id, body.grants)
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if found is None:
            raise Problem(404)
        return found

    @router.put("/{bot_id:uuid}/tools/{tool_id:uuid}", response_model=BotToolEntry)
    async def set_grant(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        tool_id: UUID,
        body: SetToolGrantRequest,
    ) -> BotToolEntry:
        current = await access(request, space_id, admin=True)
        if body.grant is None:
            raise Problem(400, "Set a tool to off, ask, or allow.")
        try:
            found = await bots.set_grants(
                current, bot_id, [ToolGrantChange(toolId=tool_id, grant=body.grant)]
            )
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        if found is None:
            raise Problem(404)
        return found[0]

    @templates.get("", response_model=list[StarterListing])
    async def list_templates(request: Request, space_id: UUID) -> list[StarterListing]:
        await access(request, space_id, admin=True)
        return listing()

    @templates.get("/{template_id}", response_model=StarterPreview)
    async def preview_template(
        request: Request, space_id: UUID, template_id: str
    ) -> StarterPreview:
        await access(request, space_id, admin=True)
        try:
            return read_template(template_id)
        except LookupError as failure:
            raise Problem(404, str(failure)) from failure

    @templates.post("/{template_id}", response_model=CreateFromTemplateResult, status_code=201)
    async def create_from_template(
        request: Request,
        response: Response,
        space_id: UUID,
        template_id: str,
        body: CreateFromTemplate,
    ) -> CreateFromTemplateResult:
        try:
            created = await starters.create(
                await access(request, space_id, admin=True),
                template_id,
                name=body.name or "",
                model_connection_id=body.modelConnectionId,
                model=body.model,
                time_zone=body.timeZone,
                parent_bot_id=body.parentBotId,
                request_id=body.requestId,
            )
        except LookupError as failure:
            raise Problem(404, str(failure)) from failure
        except BotProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        except ScheduleProblem as problem:
            raise Problem(problem.status, problem.title) from problem
        except Problem:
            raise
        response.headers["Location"] = f"/api/spaces/{space_id}/bots/{created.bot.id}"
        return created

    root.include_router(router)
    root.include_router(templates)
    return root
