"""Project membership, project content, and removal in the same tenant transaction."""

import json
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from drover.accounts.preferences import digest, units
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files import FileSettings, cleanup_pending_project_files
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.threads.service import Threads
from drover.timestamps import format_offset


class ProjectChange(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    botIds: list[UUID] | None = None
    # Left out, the project keeps its knowledge base. Null takes it away.
    knowledgeBaseId: UUID | None = None


class BoardSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    cancelRuns: bool = Field(default=False, strict=True)


class Membership(BaseModel):
    projectId: UUID | None = None


class CloseProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cancelRuns: bool = Field(default=False, strict=True)


class ProjectSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    projectQuietDays: int = Field(ge=1, le=90, strict=True)


class ClosePreview(BaseModel):
    openCards: int
    needsYou: int
    liveBoardRuns: int


class ProjectSummary(BaseModel):
    id: UUID
    name: str
    showProjectBoards: bool
    boardEnabled: bool | None
    boardsAllowed: bool
    hasBoardHistory: bool
    description: str
    instructions: str
    botIds: list[UUID] | None
    knowledgeBaseId: UUID | None
    createdAt: str
    updatedAt: str
    closedAt: str | None = None
    status: str | None = None


def boards_allowed(policy: Policy, settings: str) -> bool:
    return (
        policy.enabled("AllowProjectBoards")
        and json.loads(settings).get("allow_project_boards", True) is True
    )


def view(row: asyncpg.Record, policy: Policy) -> dict[str, object]:
    return {
        "id": row["id"],
        "name": row["name"],
        "showProjectBoards": row.get("show_boards") is True,
        "boardEnabled": row["board_enabled"],
        "boardsAllowed": boards_allowed(policy, row.get("space_settings", "{}")),
        "hasBoardHistory": bool(row.get("board_number") or 0) > 0,
        "description": row["description"],
        "instructions": row["instructions"],
        "botIds": row["bot_ids"] or None,
        "knowledgeBaseId": row["knowledge_base_id"],
        "createdAt": format_offset(row["created_at"]),
        "updatedAt": format_offset(row["updated_at"]),
        **(
            {
                "closedAt": format_offset(row["closed_at"]) if row.get("closed_at") else None,
                "status": row.get("status"),
            }
            if boards_allowed(policy, row.get("space_settings", "{}"))
            else {}
        ),
    }


def quiet_days(settings: str) -> int:
    value = json.loads(settings).get("project_quiet_days", 7)
    return value if isinstance(value, int) and 1 <= value <= 90 else 7


def snapshot(row: asyncpg.Record | None) -> dict[str, object] | None:
    if row is None:
        return None
    return {
        "name": row["name"],
        "botIds": list(map(str, row["bot_ids"])),
        "knowledgeBaseId": str(row["knowledge_base_id"]) if row["knowledge_base_id"] else None,
        "descriptionSha256": digest(row["description"]),
        "instructionsLength": units(row["instructions"]),
        "instructionsSha256": digest(row["instructions"]),
    }


async def audit(
    work: TenantWork,
    space: UUID,
    user: UUID,
    project: UUID,
    old: asyncpg.Record | None,
    new: asyncpg.Record | None,
) -> None:
    action = "created" if old is None else "removed" if new is None else "updated"
    await work.connection.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,$4,'project',$5,$6)""",
        uuid4(),
        space,
        user,
        "project." + action,
        project,
        json.dumps({"before": snapshot(old), "after": snapshot(new)}),
    )


async def require_admin(work: TenantWork, space: UUID, user: UUID) -> None:
    # Hold membership through the project mutation and its audit entry.
    role = await work.connection.fetchval(
        "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE",
        space,
        user,
    )
    if not role:
        raise Problem(404)
    if role not in {"owner", "admin"}:
        raise Problem(403)


async def remove_project(
    pool: DatabasePool, space: UUID, user: UUID, project: UUID, *, include_board: bool = False
) -> bool:
    """Whether the space had the project. Its stored bytes are left staged for deletion."""
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        await require_admin(work, space, user)
        db = work.connection
        old = await db.fetchrow(
            "SELECT * FROM projects WHERE id=$1 FOR UPDATE",
            project,
        )
        if not old:
            return False
        if old["board_number"] > 0 and not include_board:
            raise Problem(409, "Confirm removal of the project board and its history.")
        if old["board_enabled"] is not False:
            from drover.board_runs import revoke

            await revoke(work, project)
        # PostgreSQL stages storage cleanup via trg_files_project_delete in this transaction.
        await db.execute("DELETE FROM files WHERE project_id=$1", project)
        await db.execute("SELECT sys.clear_project_threads($1)", project)
        for row in await db.fetch(
            "DELETE FROM sandbox_secrets WHERE project_id=$1 RETURNING id,secret_id,name",
            project,
        ):
            await db.execute(
                "DELETE FROM secrets WHERE id=$1 AND kind='sandbox_environment'",
                row["secret_id"],
            )
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,'sandbox_secret.deleted','sandbox_secret',$4,$5)""",
                uuid4(),
                space,
                user,
                row["id"],
                json.dumps({"name": row["name"]}),
            )
        await db.execute("DELETE FROM projects WHERE id=$1", project)
        await audit(work, space, user, project, old, None)
        await work.commit()
    return True


def project_routes(
    auth: Authentication, pool: DatabasePool, settings: FileSettings, policy: Policy
) -> APIRouter:
    offered = policy.enabled("AllowProjectBoards")
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def access(request: Request, space: UUID) -> UUID:
        identity, _ = await auth.require_member(request, space)
        return identity.user_id

    @router.put("/projects/board-preference")
    async def preference(request: Request, space_id: UUID, body: BoardSetting) -> BoardSetting:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if body.enabled and not boards_allowed(
                policy,
                await work.connection.fetchval(
                    "SELECT settings FROM spaces WHERE id=sys.current_space()"
                ),
            ):
                raise Problem(403)
            updated = await work.connection.fetchval(
                """UPDATE memberships SET show_project_boards=$1
                   WHERE space_id=sys.current_space() AND user_id=sys.current_user_id()
                   RETURNING show_project_boards""",
                body.enabled,
            )
            if updated is None:
                raise Problem(404)
            await work.commit()
            return BoardSetting(enabled=updated, cancelRuns=False)

    @router.get("/projects/settings")
    async def read_settings(request: Request, space_id: UUID) -> ProjectSettings:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            from drover.work import require_boards

            settings = await require_boards(work, policy)
            return ProjectSettings(projectQuietDays=quiet_days(settings or "{}"))

    @router.put("/projects/settings")
    async def write_settings(
        request: Request, space_id: UUID, body: ProjectSettings
    ) -> ProjectSettings:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            from drover.work import require_boards

            await require_boards(work, policy)
            await require_admin(work, space_id, user)
            await work.connection.execute(
                """UPDATE spaces SET settings=jsonb_set(settings,'{project_quiet_days}',to_jsonb($1::int))
                   WHERE id=sys.current_space()""",
                body.projectQuietDays,
            )
            await work.commit()
            return body

    @router.get("/projects")
    async def projects(request: Request, space_id: UUID) -> list[dict[str, object]]:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            return [
                view(r, policy)
                for r in await work.connection.fetch(
                    """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) AS show_boards,
                      CASE WHEN p.closed_at IS NOT NULL THEN 'closed'
                           WHEN p.board_enabled IS FALSE THEN NULL
                           WHEN EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id AND c.stage='blocked')
                             THEN 'blocked'
                           WHEN EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id AND c.stage='working')
                             THEN 'working'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id)
                             THEN 'no_work_yet'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id
                             AND c.stage NOT IN ('complete','dropped')) THEN 'all_complete'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id
                             AND c.stage NOT IN ('planned','complete','dropped')) THEN 'planned'
                           ELSE 'working' END AS status
                      FROM projects p ORDER BY p.updated_at DESC,p.id DESC"""
                    if offered
                    else "SELECT * FROM projects ORDER BY updated_at DESC,id DESC"
                )
            ]

    @router.get("/projects/{project_id:uuid}")
    async def project(request: Request, space_id: UUID, project_id: UUID) -> dict[str, object]:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) AS show_boards,
                      CASE WHEN p.closed_at IS NOT NULL THEN 'closed'
                           WHEN p.board_enabled IS FALSE THEN NULL
                           WHEN EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id AND c.stage='blocked')
                             THEN 'blocked'
                           WHEN EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id AND c.stage='working')
                             THEN 'working'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id)
                             THEN 'no_work_yet'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id
                             AND c.stage NOT IN ('complete','dropped')) THEN 'all_complete'
                           WHEN NOT EXISTS (SELECT FROM board_cards c WHERE c.project_id=p.id
                             AND c.stage NOT IN ('planned','complete','dropped')) THEN 'planned'
                           ELSE 'working' END AS status
                      FROM projects p WHERE p.id=$1"""
                if offered
                else "SELECT * FROM projects WHERE id=$1",
                project_id,
            )
            if not row:
                raise Problem(404)
            return view(row, policy)

    @router.get("/projects/{project_id:uuid}/threads")
    async def conversations(
        request: Request, space_id: UUID, project_id: UUID
    ) -> list[dict[str, object]]:
        user = await access(request, space_id)
        return await Threads(pool, space_id, user).list_threads(project=project_id)

    async def change(
        request: Request, space: UUID, body: ProjectChange, project: UUID | None = None
    ) -> dict[str, object]:
        user = await access(request, space)
        async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
            await require_admin(work, space, user)
            db = work.connection
            old = (
                await db.fetchrow(
                    """SELECT *, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) AS show_boards FROM projects WHERE id=$1 FOR UPDATE"""
                    if offered
                    else "SELECT * FROM projects WHERE id=$1 FOR UPDATE",
                    project,
                )
                if project
                else None
            )
            if project and not old:
                raise Problem(404)
            name = (body.name if body.name is not None else old["name"] if old else "").strip()
            instructions = (
                body.instructions
                if body.instructions is not None
                else old["instructions"]
                if old
                else ""
            )
            description = (
                body.description.strip()
                if body.description is not None
                else old["description"]
                if old
                else ""
            )
            bots = (
                sorted(set(body.botIds))
                if body.botIds is not None
                else old["bot_ids"]
                if old
                else []
            )
            base = (
                body.knowledgeBaseId
                if "knowledgeBaseId" in body.model_fields_set
                else old["knowledge_base_id"]
                if old
                else None
            )
            if not name or units(name) > 200:
                raise Problem(400, "Give the project a name of up to 200 characters.")
            if units(description) > 500:
                raise Problem(400, "Keep the description to 500 characters or fewer.")
            if body.botIds and len(bots) != await db.fetchval(
                "SELECT count(*) FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[]) AND status<>'removed'",
                bots,
            ):
                raise Problem(400, "Choose bots that are still in this space.")
            if units(instructions) > 32000:
                raise Problem(400, "Keep the instructions under 32000 characters.")
            if body.knowledgeBaseId and not await db.fetchval(
                "SELECT true FROM knowledge_bases WHERE id=$1 FOR KEY SHARE", base
            ):
                raise Problem(400, "Choose a knowledge base that is still in this space.")
            if old and (name, description, instructions, bots, base) == (
                old["name"],
                old["description"],
                old["instructions"],
                old["bot_ids"],
                old["knowledge_base_id"],
            ):
                return view(old, policy)
            if project is None:
                project = uuid7()
                new = await db.fetchrow(
                    """INSERT INTO projects(id,space_id,name,description,instructions,bot_ids,
                  knowledge_base_id) VALUES($1,$2,$3,$4,$5,$6,$7) RETURNING *, CASE WHEN $8 THEN (SELECT settings FROM spaces WHERE id=sys.current_space()) END AS space_settings, CASE WHEN $8 THEN
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) END AS show_boards""",
                    project,
                    space,
                    name,
                    description,
                    instructions,
                    bots,
                    base,
                    offered,
                )
            else:
                new = await db.fetchrow(
                    """UPDATE projects SET name=$2,description=$3,instructions=$4,bot_ids=$5,
                    knowledge_base_id=$6,updated_at=now() WHERE id=$1 RETURNING *, CASE WHEN $7 THEN (SELECT settings FROM spaces WHERE id=sys.current_space()) END AS space_settings, CASE WHEN $7 THEN
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) END AS show_boards""",
                    project,
                    name,
                    description,
                    instructions,
                    bots,
                    base,
                    offered,
                )
            if not new:
                raise Problem(409)
            if old and old["board_enabled"] is not False:
                from drover.board_runs import revoke

                await revoke(work, project)
            await audit(work, space, user, project, old, new)
            await work.commit()
            return view(new, policy)

    @router.post("/projects", status_code=201)
    async def create(
        request: Request, response: Response, space_id: UUID, body: ProjectChange
    ) -> dict[str, object]:
        result = await change(request, space_id, body)
        response.headers["location"] = f"/api/spaces/{space_id}/projects/{result['id']}"
        return result

    @router.put("/projects/{project_id:uuid}")
    async def update(
        request: Request, space_id: UUID, project_id: UUID, body: ProjectChange
    ) -> dict[str, object]:
        return await change(request, space_id, body, project_id)

    @router.put("/threads/{thread_id:uuid}/project")
    async def assign(
        request: Request, space_id: UUID, thread_id: UUID, body: Membership
    ) -> dict[str, object]:
        user = await access(request, space_id)
        return await Threads(pool, space_id, user).assign(thread_id, body.projectId)

    @router.delete("/projects/{project_id:uuid}", status_code=204)
    async def remove(
        request: Request, space_id: UUID, project_id: UUID, includeBoard: bool = False
    ) -> None:
        user = await access(request, space_id)
        removed = await remove_project(pool, space_id, user, project_id, include_board=includeBoard)
        # Also for a project already gone: a repeated request deletes the bytes the first left.
        await cleanup_pending_project_files(pool, settings, space_id, user, project_id)
        if not removed:
            raise Problem(404)

    @router.get("/projects/{project_id:uuid}/close-preview")
    async def close_preview(request: Request, space_id: UUID, project_id: UUID) -> ClosePreview:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            from drover.desk import collect_needs_you
            from drover.work import require_boards

            settings = await require_boards(work, policy)
            await require_admin(work, space_id, user)
            row = await work.connection.fetchrow(
                "SELECT board_enabled FROM projects WHERE id=$1", project_id
            )
            if not row or row["board_enabled"] is False:
                raise Problem(404)
            open_cards = await work.connection.fetchval(
                """SELECT count(*) FROM board_cards WHERE project_id=$1
                   AND stage NOT IN ('complete','dropped')""",
                project_id,
            )
            needs = await collect_needs_you(
                work, space_id, user, True, policy, settings, project_id=project_id
            )
            live = await work.connection.fetchval(
                """SELECT count(*) FROM runs WHERE board_project_id=$1 AND board_number IS NOT NULL
                   AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL""",
                project_id,
            )
            return ClosePreview(
                openCards=int(open_cards or 0),
                needsYou=len(needs),
                liveBoardRuns=int(live or 0),
            )

    @router.post("/projects/{project_id:uuid}/close")
    async def close_project(
        request: Request, space_id: UUID, project_id: UUID, body: CloseProject
    ) -> ProjectSummary:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            from drover.work import require_boards

            await require_boards(work, policy)
            await require_admin(work, space_id, user)
            db = work.connection
            row = await db.fetchrow("SELECT * FROM projects WHERE id=$1 FOR UPDATE", project_id)
            if not row or row["board_enabled"] is False:
                raise Problem(404)
            if row["closed_at"] is not None:
                fresh = await db.fetchrow(
                    """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                          (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                              AND user_id=sys.current_user_id()) AS show_boards FROM projects p WHERE p.id=$1""",
                    project_id,
                )
                return ProjectSummary.model_validate(view(fresh or row, policy))
            live = await db.fetchval(
                """SELECT count(*) FROM runs WHERE board_project_id=$1 AND board_number IS NOT NULL
                   AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL""",
                project_id,
            )
            if live and not body.cancelRuns:
                raise Problem(409, "Cancel live board runs before closing this project.")
            if live:
                from drover.board_runs import revoke

                await revoke(work, project_id)
            await db.execute(
                "UPDATE projects SET closed_at=now() WHERE id=$1 AND closed_at IS NULL",
                project_id,
            )
            await db.execute(
                """UPDATE board_events SET confirmed=false,confirmed_by=NULL WHERE source_id IN
                   (SELECT id FROM board_sources WHERE project_id=$1)""",
                project_id,
            )
            await db.execute(
                """UPDATE board_sources SET automation_enabled=false,finish_merge=false,
                       review_bot=NULL,review_member=NULL
                   WHERE project_id=$1""",
                project_id,
            )
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                   VALUES($1,$2,'user',$3,'project.closed','project',$4,'{}')""",
                uuid7(),
                space_id,
                user,
                project_id,
            )
            fresh = await db.fetchrow(
                """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) AS show_boards FROM projects p WHERE p.id=$1""",
                project_id,
            )
            await work.commit()
            return ProjectSummary.model_validate(view(fresh or row, policy))

    @router.post("/projects/{project_id:uuid}/reopen")
    async def reopen_project(request: Request, space_id: UUID, project_id: UUID) -> ProjectSummary:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            from drover.work import require_boards

            await require_boards(work, policy)
            await require_admin(work, space_id, user)
            db = work.connection
            row = await db.fetchrow("SELECT * FROM projects WHERE id=$1 FOR UPDATE", project_id)
            if not row or row["board_enabled"] is False:
                raise Problem(404)
            if row["closed_at"] is None:
                fresh = await db.fetchrow(
                    """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                          (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                              AND user_id=sys.current_user_id()) AS show_boards FROM projects p WHERE p.id=$1""",
                    project_id,
                )
                return ProjectSummary.model_validate(view(fresh or row, policy))
            await db.execute("UPDATE projects SET closed_at=NULL WHERE id=$1", project_id)
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                   VALUES($1,$2,'user',$3,'project.reopened','project',$4,'{}')""",
                uuid7(),
                space_id,
                user,
                project_id,
            )
            fresh = await db.fetchrow(
                """SELECT p.*, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings,
                      (SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space()
                          AND user_id=sys.current_user_id()) AS show_boards FROM projects p WHERE p.id=$1""",
                project_id,
            )
            await work.commit()
            return ProjectSummary.model_validate(view(fresh or row, policy))

    return router
