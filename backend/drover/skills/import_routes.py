"""Bring skills in from outside the space. Owners and admins review, then confirm."""

import asyncio
from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.extensions.package import parse
from drover.files.inspection import clean_name
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.policy import UNLIMITED, Policy
from drover.skills import imports
from drover.skills.contents import SkillContents
from drover.skills.document import SkillProblem
from drover.skills.fetch import fetch, read_link
from drover.skills.folders import ImportLimits
from drover.skills.imports import ImportedSkills, Package, SkillImport, SkillReview, SkillSource
from drover.skills.service import Origin

type Folders = Annotated[list[str], Query(default_factory=list, max_length=50)]


def import_limits(policy: Policy, files: FileSettings) -> ImportLimits:
    """MaxFileBytes still bounds an import where its own rule sets no limit."""
    most = policy.limit("MaxSkillImportBytes")
    return ImportLimits(
        files.max_file_bytes if most == UNLIMITED else min(most, files.max_file_bytes),
        policy.limit("MaxSkillFiles"),
    )


def skill_import_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, files: FileSettings
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/skills")
    limits = import_limits(policy, files)

    async def access(request: Request, space: UUID) -> tuple[UUID, TenantScope]:
        who, role = await auth.require_member(request, space)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        return who.user_id, TenantScope(pool.raw_pool, TenantContext(space, who.user_id))

    async def unpack(content: bytes, origin: Origin, below: str, folders: Sequence[str]) -> Package:
        return await asyncio.to_thread(
            imports.unpack, content, origin, limits, below=below, chosen=folders
        )

    async def from_link(link: str, folders: Sequence[str]) -> Package:
        found = read_link(link)
        content = await fetch(found, limits, private=policy.enabled("AllowPrivateAddresses"))
        url = f"https://{found.origin}"
        return await unpack(content, Origin(found.origin, url), found.below, folders)

    async def from_extension(scope: TenantScope, extension: UUID, part: int) -> Package:
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                "SELECT name,package FROM extension_installs WHERE id=$1", extension
            )
        skills = parse(row["package"], policy, stored=True).skills if row else []
        if row is None or part >= len(skills):
            raise Problem(404)
        return await unpack(skills[part].document.encode(), Origin(row["name"]), "", [])

    async def read(scope: TenantScope, source: SkillSource) -> Package:
        try:
            if source.extensionId is not None:
                return await from_extension(scope, source.extensionId, source.part)
            return await from_link(source.link or "", source.folders)
        except SkillProblem as problem:
            raise Problem(400, str(problem)) from problem

    async def uploaded(request: Request, name: str, folders: Sequence[str]) -> Package:
        content = bytearray()
        try:
            async for chunk in request.stream():
                content += chunk
                if len(content) > limits.bytes:
                    raise limits.too_large("This file is larger")
            return await unpack(bytes(content), Origin(clean_name(name)), "", folders)
        except SkillProblem as problem:
            raise Problem(400, str(problem)) from problem

    async def keep(
        space: UUID, user: UUID, scope: TenantScope, package: Package, reviewed: str
    ) -> ImportedSkills:
        contents = SkillContents(pool, files, space)
        return await imports.keep(scope, space, user, policy, contents, package, reviewed)

    @router.post("/import/review")
    async def review_source(request: Request, space_id: UUID, body: SkillSource) -> SkillReview:
        _, scope = await access(request, space_id)
        return await imports.review(scope, space_id, policy, await read(scope, body))

    @router.post("/import")
    async def import_source(request: Request, space_id: UUID, body: SkillImport) -> ImportedSkills:
        user, scope = await access(request, space_id)
        return await keep(space_id, user, scope, await read(scope, body), body.reviewed)

    @router.post("/import-file/review")
    async def review_file(
        request: Request, space_id: UUID, folders: Folders, name: str = ""
    ) -> SkillReview:
        _, scope = await access(request, space_id)
        return await imports.review(scope, space_id, policy, await uploaded(request, name, folders))

    @router.post("/import-file")
    async def import_file(
        request: Request, space_id: UUID, reviewed: str, folders: Folders, name: str = ""
    ) -> ImportedSkills:
        user, scope = await access(request, space_id)
        return await keep(space_id, user, scope, await uploaded(request, name, folders), reviewed)

    return router
