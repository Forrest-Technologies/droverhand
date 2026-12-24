"""A space's skill library. Members read and download; owners and admins change."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.policy import Policy
from drover.skills import service
from drover.skills.contents import SkillContents, read_files
from drover.skills.document import archive
from drover.skills.service import (
    BotSkillProposals,
    BotSkills,
    SkillBody,
    SkillDetail,
    SkillLibrary,
)


def skill_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, files: FileSettings
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def access(
        request: Request, space: UUID, *, change: bool = False
    ) -> tuple[UUID, TenantScope]:
        who, role = await auth.require_member(request, space)
        if change and role not in {"owner", "admin"}:
            raise Problem(403)
        return who.user_id, TenantScope(pool.raw_pool, TenantContext(space, who.user_id))

    @router.get("/skills")
    async def library(request: Request, space_id: UUID) -> SkillLibrary:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await service.library(work, space_id, policy)

    @router.get("/skills/{skill_id:uuid}")
    async def detail(request: Request, space_id: UUID, skill_id: UUID) -> SkillDetail:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await service.detail(work, skill_id)

    @router.get("/skills/{skill_id:uuid}/download", response_class=Response)
    async def download(request: Request, space_id: UUID, skill_id: UUID) -> Response:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            skill = await service.detail(work, skill_id)
            file = await work.connection.fetchval(
                "SELECT content_file_id FROM skills WHERE id=$1", skill_id
            )
        others = {}
        if file is not None:
            stored = SkillContents(files, space_id).path(file)
            others = await read_files(stored, [other.path for other in skill.files])
        return Response(
            await asyncio.to_thread(archive, skill.name, skill.document, skill.updatedAt, others),
            media_type="application/zip",
            headers={"content-disposition": f'attachment; filename="{skill.name}.zip"'},
        )

    @router.post("/skills", status_code=201)
    async def create(
        request: Request, response: Response, space_id: UUID, body: SkillBody
    ) -> SkillDetail:
        user, scope = await access(request, space_id, change=True)
        async with scope.begin() as work:
            skill = await service.save(work, space_id, user, body, policy, None)
            await work.commit()
        response.headers["location"] = f"/api/spaces/{space_id}/skills/{skill.id}"
        return skill

    @router.put("/skills/{skill_id:uuid}")
    async def update(
        request: Request, space_id: UUID, skill_id: UUID, body: SkillBody
    ) -> SkillDetail:
        user, scope = await access(request, space_id, change=True)
        async with scope.begin() as work:
            skill = await service.save(work, space_id, user, body, policy, skill_id)
            await work.commit()
        return skill

    @router.delete("/skills/{skill_id:uuid}", status_code=204)
    async def remove(request: Request, space_id: UUID, skill_id: UUID) -> None:
        user, scope = await access(request, space_id, change=True)
        async with scope.begin() as work:
            await service.remove(work, space_id, user, skill_id)
            await work.commit()

    @router.put("/skills/bot-proposals")
    async def bot_proposals(
        request: Request, space_id: UUID, body: BotSkillProposals
    ) -> BotSkillProposals:
        user, scope = await access(request, space_id, change=True)
        async with scope.begin() as work:
            await service.let_bots_propose(work, space_id, user, policy, on=body.enabled)
            await work.commit()
        return body

    @router.get("/bots/{bot_id:uuid}/skills")
    async def for_bot(request: Request, space_id: UUID, bot_id: UUID) -> BotSkills:
        _, scope = await access(request, space_id)
        async with scope.begin() as work:
            return await service.for_bot(work, space_id, bot_id, policy)

    async def switch(
        request: Request, space_id: UUID, bot_id: UUID, skill_id: UUID, *, on: bool
    ) -> None:
        user, scope = await access(request, space_id, change=True)
        async with scope.begin() as work:
            await service.switch(work, space_id, user, bot_id, skill_id, policy, on=on)
            await work.commit()

    @router.put("/bots/{bot_id:uuid}/skills/{skill_id:uuid}", status_code=204)
    async def enable(request: Request, space_id: UUID, bot_id: UUID, skill_id: UUID) -> None:
        await switch(request, space_id, bot_id, skill_id, on=True)

    @router.delete("/bots/{bot_id:uuid}/skills/{skill_id:uuid}", status_code=204)
    async def disable(request: Request, space_id: UUID, bot_id: UUID, skill_id: UUID) -> None:
        await switch(request, space_id, bot_id, skill_id, on=False)

    return router
