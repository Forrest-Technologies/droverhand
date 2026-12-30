"""Shared project work. Every writer locks the project before checking the graph."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from drover import board_runs
from drover.accounts.routes import Authentication
from drover.catalog import sync_builtins_if_changed
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import Policy
from drover.projects import BoardSetting, boards_allowed, require_admin

Stage = Literal["backlog", "ready", "working", "review", "done", "dropped"]
Number = Annotated[int, Field(gt=0, le=2147483647, strict=True)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)

    @field_validator("*")
    @classmethod
    def valid_text(cls, value: object) -> object:
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid text")
        return value


class NewCard(Input):
    requestId: UUID
    title: str = Field(max_length=200)
    body: str = Field(default="", min_length=0, max_length=8000)


class CardEdit(Input):
    startBot: bool = Field(default=False, strict=True)
    revision: Number
    title: str = Field(max_length=200)
    body: str = Field(min_length=0, max_length=8000)
    stage: Stage
    blocked: str = Field(min_length=0, max_length=500)
    summary: str = Field(min_length=0, max_length=2000)
    memberId: UUID | None
    botId: UUID | None
    parents: list[Number] = Field(max_length=32)


class Comment(Input):
    body: str = Field(max_length=4000)


class Person(BaseModel):
    id: UUID
    name: str


class CardRow(BaseModel):
    number: int
    revision: int
    title: str
    stage: Stage
    blocked: str
    memberId: UUID | None
    botId: UUID | None


class BoardView(BaseModel):
    repositoriesAllowed: bool
    members: list[Person]
    cards: list[CardRow]


class SharedComment(BaseModel):
    id: UUID
    author: str
    body: str
    createdAt: str


class CardView(CardRow):
    body: str
    summary: str
    parents: list[int]
    comments: list[SharedComment]
    more: bool


@dataclass(frozen=True)
class Board:
    work: TenantWork
    space: UUID
    user: UUID
    project: UUID
    policy: Policy

    async def lock(self, *, write: bool) -> asyncpg.Record:
        db = self.work.connection
        if not await db.fetchval(
            "SELECT true FROM memberships WHERE space_id=sys.current_space() AND user_id=$1 FOR SHARE",
            self.user,
        ):
            raise Problem(404)
        row = await db.fetchrow(
            "SELECT *, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings FROM projects WHERE id=$1 FOR UPDATE"
            if write
            else "SELECT *, (SELECT settings FROM spaces WHERE id=sys.current_space()) AS space_settings FROM projects WHERE id=$1 FOR SHARE",
            self.project,
        )
        if (
            not row
            or not row["board_enabled"]
            or not boards_allowed(self.policy, row["space_settings"])
        ):
            raise Problem(404)
        return row

    async def read(self) -> BoardView:
        row = await self.lock(write=False)
        db = self.work.connection
        people = await db.fetch("""SELECT m.id,p.display_name AS name FROM memberships m
          JOIN user_profiles p ON p.user_id=m.user_id WHERE m.space_id=sys.current_space() ORDER BY p.display_name,m.id""")
        cards = await db.fetch(
            """SELECT number,revision,title,stage,blocked,member_id AS "memberId",
          bot_id AS "botId" FROM board_cards WHERE project_id=$1 ORDER BY number DESC""",
            self.project,
        )
        return BoardView(
            repositoriesAllowed=repositories_allowed(self.policy, row["space_settings"]),
            members=[Person(**dict(p)) for p in people],
            cards=[CardRow(**dict(c)) for c in cards],
        )

    async def detail(self, number: int, before: UUID | None = None) -> CardView:
        db = self.work.connection
        card = await db.fetchrow(
            """SELECT number,revision,title,body,stage,blocked,summary,
          member_id AS "memberId",bot_id AS "botId", ARRAY(SELECT parent FROM board_links
          WHERE project_id=$1 AND child=$2 ORDER BY parent) AS parents
          FROM board_cards WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
        )
        if not card:
            raise Problem(404)
        comments = await db.fetch(
            """SELECT c.id,coalesce(p.display_name,'Former member') AS author,
          c.body,c.created_at FROM board_comments c LEFT JOIN user_profiles p ON p.user_id=c.author
          WHERE c.project_id=$1 AND number=$2 AND ($3::uuid IS NULL OR c.id<$3)
          ORDER BY c.id DESC LIMIT 51""",
            self.project,
            number,
            before,
        )
        return CardView(
            **dict(card),
            comments=[
                SharedComment(
                    id=c["id"],
                    author=c["author"],
                    body=c["body"],
                    createdAt=c["created_at"].isoformat(),
                )
                for c in comments[:50]
            ],
            more=len(comments) > 50,
        )

    async def create(self, body: NewCard) -> CardView:
        project = await self.lock(write=True)
        db = self.work.connection
        found = await db.fetchval(
            """SELECT number FROM board_cards WHERE project_id=$1
          AND creator=$2 AND request_id=$3""",
            self.project,
            self.user,
            body.requestId,
        )
        if found is not None:
            return await self.detail(found)
        if project["board_number"] >= _lower(
            self.policy.values["MaxBoardCardsPerProject"],
            json.loads(project["space_settings"]).get("max_board_cards_per_project"),
        ):
            raise Problem(409, "This project has reached its card limit.")
        number = await db.fetchval(
            "UPDATE projects SET board_number=board_number+1 WHERE id=$1 RETURNING board_number",
            self.project,
        )
        await db.execute(
            """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,body)
          VALUES($1,$2,$3,$4,$5,$6,$7)""",
            self.space,
            self.project,
            number,
            body.requestId,
            self.user,
            body.title,
            body.body,
        )
        return await self.detail(number)

    async def edit(self, number: int, body: CardEdit, *, reporting: bool = False) -> CardView:
        project = await self.lock(write=True)
        db = self.work.connection
        old = await db.fetchrow(
            "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR UPDATE",
            self.project,
            number,
        )
        if not old:
            raise Problem(404)
        if old["revision"] != body.revision:
            raise Problem(409, "This card changed. Reload it before saving.")
        if old["stage"] in {"done", "dropped"}:
            raise Problem(409, "This card is in history.")
        if (old["blocked"] and body.stage != old["stage"]) or (
            body.blocked and body.stage in {"done", "dropped"}
        ):
            raise Problem(409, "Clear the blocker before moving this card.")
        if body.stage == "done" and not body.summary:
            raise Problem(400, "Add a completion summary.")
        if body.stage != "done" and body.summary:
            raise Problem(400, "Only completed cards have a summary.")
        if body.botId and body.memberId:
            raise Problem(400, "Choose one assignee.")
        if body.botId and (
            (project["bot_ids"] and body.botId not in project["bot_ids"])
            or not await db.fetchval(
                "SELECT true FROM bots WHERE id=$1 AND status='active' AND NOT is_chat_host FOR SHARE",
                body.botId,
            )
        ):
            raise Problem(400, "Choose an active project bot.")
        if body.memberId and not await db.fetchval(
            "SELECT true FROM memberships WHERE space_id=sys.current_space() AND id=$1 FOR SHARE",
            body.memberId,
        ):
            raise Problem(400, "Choose a current space member.")
        if body.stage == "dropped" and await db.fetchval(
            """SELECT true FROM board_links l JOIN board_cards c
            ON c.project_id=l.project_id AND c.number=l.child WHERE l.project_id=$1 AND l.parent=$2
            AND c.stage NOT IN ('done','dropped')""",
            self.project,
            number,
        ):
            raise Problem(409, "Remove this prerequisite from open cards first.")
        if body.parents:
            valid = await db.fetchval(
                """WITH RECURSIVE ancestors(n) AS (
                SELECT unnest($3::integer[]) UNION
                SELECT l.parent FROM board_links l JOIN ancestors a ON l.child=a.n WHERE l.project_id=$1)
                SELECT NOT EXISTS(SELECT FROM ancestors WHERE n=$2)
                AND (SELECT count(*) FROM board_cards WHERE project_id=$1 AND number=ANY($3)
                AND stage<>'dropped' AND ($4 OR stage='done'))=cardinality($3)""",
                self.project,
                number,
                body.parents,
                body.stage in {"backlog", "dropped"},
            )
            if not valid:
                raise Problem(
                    409,
                    "Check for missing, repeated or circular prerequisites. Finish them before advancing.",
                )
        if body.startBot:
            expected = (await self.detail(number)).model_dump(
                exclude={"number", "comments", "more"}
            )
            if body.model_dump(exclude={"startBot"}) != expected:
                raise Problem(409, "Save changes before starting a bot.")
            await board_runs.request_work(self.work, self.project, old)
            return await self.detail(number)
        if not reporting:
            await board_runs.revoke(self.work, self.project, number)
        await db.execute(
            """DELETE FROM board_links WHERE project_id=$1 AND child=$2""", self.project, number
        )
        if body.parents:
            await db.execute(
                """INSERT INTO board_links(space_id,project_id,child,parent)
              SELECT $1,$2,$3,unnest($4::integer[])""",
                self.space,
                self.project,
                number,
                body.parents,
            )
        await db.execute(
            """UPDATE board_cards SET title=$3,body=$4,stage=$5,blocked=$6,summary=$7,
          member_id=$8,bot_id=$9,revision=revision+1,updated_at=now() WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
            body.title,
            body.body,
            body.stage,
            body.blocked,
            body.summary,
            body.memberId,
            body.botId,
        )
        return await self.detail(number)

    async def comment(self, number: int, body: Comment) -> CardView:
        await self.lock(write=True)
        status = await self.work.connection.execute(
            """INSERT INTO board_comments(space_id,project_id,number,id,author,body)
          SELECT space_id,project_id,number,$3,$4,$5 FROM board_cards WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
            uuid7(),
            self.user,
            body.body,
        )
        if status == "INSERT 0 0":
            raise Problem(404)
        return await self.detail(number)


def board_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/projects/{project_id:uuid}/board")

    @asynccontextmanager
    async def access(request: Request, space: UUID, project: UUID) -> AsyncIterator[Board]:
        identity, _ = await auth.require_member(request, space)
        async with TenantScope(
            pool.raw_pool, TenantContext(space, identity.user_id)
        ).begin() as work:
            yield Board(work, space, identity.user_id, project, policy)
            await work.commit()

    @router.put("")
    async def configure(
        request: Request, space_id: UUID, project_id: UUID, body: BoardSetting
    ) -> BoardSetting:
        async with access(request, space_id, project_id) as board:
            await require_admin(board.work, space_id, board.user)
            if not await board.work.connection.fetchval(
                "SELECT show_project_boards FROM memberships WHERE space_id=sys.current_space() AND user_id=sys.current_user_id() FOR SHARE"
            ) or not boards_allowed(
                policy,
                await board.work.connection.fetchval(
                    "SELECT settings FROM spaces WHERE id=sys.current_space()"
                ),
            ):
                raise Problem(403)
            db = board.work.connection
            row = await db.fetchrow(
                "SELECT board_enabled FROM projects WHERE id=$1 FOR UPDATE", project_id
            )
            if not row:
                raise Problem(404)
            if body.enabled:
                await sync_builtins_if_changed(board.work, space_id, boards=True)
            if bool(row["board_enabled"]) != body.enabled:
                if not body.enabled:
                    await board_runs.revoke(board.work, project_id)
                    await db.execute(
                        """UPDATE board_events SET confirmed=false WHERE source_id IN
                        (SELECT id FROM board_sources WHERE project_id=$1)""",
                        project_id,
                    )
                    await db.execute(
                        "UPDATE board_sources SET finish_merge=false,review_bot=NULL,review_member=NULL WHERE project_id=$1",
                        project_id,
                    )
                elif row["board_enabled"] is False:
                    await db.execute(
                        "UPDATE board_sources SET bound_at=now(),cursor=1 WHERE project_id=$1",
                        project_id,
                    )
                await db.execute(
                    "UPDATE projects SET board_enabled=$2 WHERE id=$1", project_id, body.enabled
                )
                await db.execute(
                    """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                  VALUES($1,$2,'user',$3,$4,'project',$5,'{}')""",
                    uuid7(),
                    space_id,
                    board.user,
                    "board.enabled" if body.enabled else "board.disabled",
                    project_id,
                )
            return body

    @router.get("")
    async def read(request: Request, space_id: UUID, project_id: UUID) -> BoardView:
        async with access(request, space_id, project_id) as board:
            return await board.read()

    @router.post("/cards")
    async def create(request: Request, space_id: UUID, project_id: UUID, body: NewCard) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.create(body)

    @router.get("/cards/{number:int}")
    async def show(
        request: Request,
        space_id: UUID,
        project_id: UUID,
        number: Number,
        before: UUID | None = None,
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            await board.lock(write=False)
            return await board.detail(number, before)

    @router.put("/cards/{number:int}")
    async def edit(
        request: Request, space_id: UUID, project_id: UUID, number: Number, body: CardEdit
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.edit(number, body)

    @router.post("/cards/{number:int}/comments")
    async def comment(
        request: Request, space_id: UUID, project_id: UUID, number: Number, body: Comment
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.comment(number, body)

    return router


def repositories_allowed(policy: Policy, settings: str) -> bool:
    return (
        boards_allowed(policy, settings)
        and policy.enabled("AllowGitHostEvents")
        and json.loads(settings).get("allow_git_host_events", True) is True
    )
