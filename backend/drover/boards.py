"""Shared project work. Every writer locks the project before checking the graph."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from drover import board_runs
from drover.accounts.routes import Authentication
from drover.catalog import sync_builtins_if_changed
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import Policy
from drover.projects import BoardSetting, boards_allowed, require_admin
from drover.work import LEGACY, LEGACY_STAGE, require_stage, touch_project

Stage = Literal["planned", "working", "blocked", "complete", "dropped"]
Number = Annotated[int, Field(gt=0, le=2147483647, strict=True)]
_OPEN = ("planned", "working", "blocked")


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
    blocked: str = Field(default="", min_length=0, max_length=500)


class CardEdit(Input):
    startBot: bool = Field(default=False, strict=True)
    revision: Number
    title: str = Field(max_length=200)
    body: str = Field(min_length=0, max_length=8000)
    stage: str
    blocked: str = Field(min_length=0, max_length=500)
    summary: str = Field(min_length=0, max_length=2000)
    memberId: UUID | None
    botId: UUID | None
    parents: list[Number] = Field(max_length=32)
    needsReview: bool = Field(default=False, strict=True)
    reviewUserId: UUID | None = None


class Comment(Input):
    body: str = Field(max_length=4000)


class Unblock(Input):
    revision: Number


class ReviewDecision(Input):
    revision: Number
    decision: Literal["accept", "request_changes"]
    comment: str = Field(default="", min_length=0, max_length=4000)


class Person(BaseModel):
    id: UUID
    userId: UUID
    name: str


class CardRow(BaseModel):
    number: int
    revision: int
    title: str
    stage: Stage
    blocked: str
    memberId: UUID | None
    botId: UUID | None
    resumeStage: Literal["planned", "working"] | None = None
    needsReview: bool = False
    reviewUserId: UUID | None = None
    reviewRequestedAt: str | None = None
    reviewRequestedBy: UUID | None = None
    hasLiveRun: bool = False
    liveRunId: UUID | None = None
    liveThreadId: UUID | None = None
    assigneeUnavailable: bool = False


class BoardView(BaseModel):
    repositoriesAllowed: bool
    members: list[Person]
    cards: list[CardRow]
    droppedCount: int
    closedAt: str | None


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


_CARD = """SELECT c.number,c.revision,c.title,c.body,c.stage,c.blocked,c.summary,
          c.member_id AS "memberId",c.bot_id AS "botId",c.resume_stage AS "resumeStage",
          c.needs_review AS "needsReview",c.review_user_id AS "reviewUserId",
          c.review_requested_at,c.review_requested_by AS "reviewRequestedBy",
          EXISTS (SELECT FROM runs r WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL) AS "hasLiveRun",
          (SELECT r.id FROM runs r JOIN threads th ON th.id=r.thread_id
                  WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
                  AND r.principal_user_id=sys.current_user_id() LIMIT 1) AS "liveRunId",
          (SELECT r.thread_id FROM runs r JOIN threads th ON th.id=r.thread_id
                  WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
                  AND r.principal_user_id=sys.current_user_id() LIMIT 1) AS "liveThreadId",
          CASE WHEN c.stage IN ('complete','dropped') THEN false
               WHEN c.assignee_unavailable THEN true
               WHEN c.member_id IS NOT NULL AND NOT EXISTS (
                    SELECT FROM memberships m WHERE m.id=c.member_id) THEN true
               WHEN c.bot_id IS NOT NULL AND NOT EXISTS (
                    SELECT FROM bots b WHERE b.id=c.bot_id AND b.status='active' AND NOT b.is_chat_host)
                    THEN true
               WHEN c.bot_id IS NOT NULL AND EXISTS (
                    SELECT FROM projects p WHERE p.id=c.project_id
                      AND cardinality(p.bot_ids)>0 AND NOT (c.bot_id=ANY(p.bot_ids)))
                    THEN true
               ELSE false END AS "assigneeUnavailable"
          FROM board_cards c"""


def _row(card: asyncpg.Record) -> dict[str, Any]:
    data = dict(card)
    requested = data.pop("review_requested_at", None)
    data["reviewRequestedAt"] = requested.isoformat() if requested else None
    return data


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
            or row["board_enabled"] is False
            or not boards_allowed(self.policy, row["space_settings"])
        ):
            raise Problem(404)
        if write and row["closed_at"] is not None:
            raise Problem(409, "This project is closed.")
        return row

    async def read(self) -> BoardView:
        row = await self.lock(write=False)
        db = self.work.connection
        people = await db.fetch("""SELECT m.id,m.user_id AS "userId",p.display_name AS name FROM memberships m
          JOIN user_profiles p ON p.user_id=m.user_id WHERE m.space_id=sys.current_space() ORDER BY p.display_name,m.id""")
        cards = await db.fetch(
            _CARD + " WHERE c.project_id=$1 ORDER BY c.number DESC",
            self.project,
        )
        dropped = await db.fetchval(
            "SELECT count(*) FROM board_cards WHERE project_id=$1 AND stage='dropped'",
            self.project,
        )
        closed = row["closed_at"]
        return BoardView(
            repositoriesAllowed=repositories_allowed(self.policy, row["space_settings"]),
            members=[Person(**dict(p)) for p in people],
            cards=[CardRow(**_row(c)) for c in cards],
            droppedCount=int(dropped or 0),
            closedAt=closed.isoformat() if closed else None,
        )

    async def detail(self, number: int, before: UUID | None = None) -> CardView:
        db = self.work.connection
        card = await db.fetchrow(
            """SELECT c.number,c.revision,c.title,c.body,c.stage,c.blocked,c.summary,
          c.member_id AS "memberId",c.bot_id AS "botId",c.resume_stage AS "resumeStage",
          c.needs_review AS "needsReview",c.review_user_id AS "reviewUserId",
          c.review_requested_at,c.review_requested_by AS "reviewRequestedBy",
          EXISTS (SELECT FROM runs r WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL) AS "hasLiveRun",
          (SELECT r.id FROM runs r JOIN threads th ON th.id=r.thread_id
                  WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
                  AND r.principal_user_id=sys.current_user_id() LIMIT 1) AS "liveRunId",
          (SELECT r.thread_id FROM runs r JOIN threads th ON th.id=r.thread_id
                  WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                  AND r.status IN ('queued','running','waiting') AND r.cancel_requested_at IS NULL
                  AND r.principal_user_id=sys.current_user_id() LIMIT 1) AS "liveThreadId",
          CASE WHEN c.stage IN ('complete','dropped') THEN false
               WHEN c.assignee_unavailable THEN true
               WHEN c.member_id IS NOT NULL AND NOT EXISTS (
                    SELECT FROM memberships m WHERE m.id=c.member_id) THEN true
               WHEN c.bot_id IS NOT NULL AND NOT EXISTS (
                    SELECT FROM bots b WHERE b.id=c.bot_id AND b.status='active' AND NOT b.is_chat_host)
                    THEN true
               WHEN c.bot_id IS NOT NULL AND EXISTS (
                    SELECT FROM projects p WHERE p.id=c.project_id
                      AND cardinality(p.bot_ids)>0 AND NOT (c.bot_id=ANY(p.bot_ids)))
                    THEN true
               ELSE false END AS "assigneeUnavailable",
          ARRAY(SELECT parent FROM board_links
          WHERE project_id=$1 AND child=$2 ORDER BY parent) AS parents
          FROM board_cards c WHERE c.project_id=$1 AND c.number=$2""",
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
        data = _row(card)
        return CardView(
            **data,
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
        blocked = body.blocked
        if blocked:
            await db.execute(
                """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,body,
                  stage,blocked,resume_stage)
              VALUES($1,$2,$3,$4,$5,$6,$7,'blocked',$8,'planned')""",
                self.space,
                self.project,
                number,
                body.requestId,
                self.user,
                body.title,
                body.body,
                blocked,
            )
        else:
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
        await touch_project(self.work, self.project)
        return await self.detail(number)

    async def edit(self, number: int, body: CardEdit, *, reporting: bool = False) -> CardView:
        project = await self.lock(write=True)
        db = self.work.connection
        stage = require_stage(body.stage)
        locks: list[tuple[str, UUID]] = []
        if body.memberId:
            locks.append(("id", body.memberId))
        if body.reviewUserId:
            locks.append(("user_id", body.reviewUserId))
        for kind, value in sorted(locks, key=lambda item: (item[0], str(item[1]))):
            if kind == "id":
                await db.fetchval(
                    "SELECT true FROM memberships WHERE space_id=sys.current_space() AND id=$1 FOR SHARE",
                    value,
                )
            else:
                await db.fetchval(
                    "SELECT true FROM memberships WHERE space_id=sys.current_space() AND user_id=$1 FOR SHARE",
                    value,
                )
        old = await db.fetchrow(
            "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR NO KEY UPDATE",
            self.project,
            number,
        )
        if not old:
            raise Problem(404)
        if old["revision"] != body.revision:
            raise Problem(409, "This card changed. Reload it before saving.")
        if old["stage"] in {"complete", "dropped"}:
            raise Problem(409, "This card is in history.")
        if old["stage"] == "blocked" and stage != "blocked":
            raise Problem(409, "Unblock this card to move it.")
        blocked = body.blocked
        resume = old["resume_stage"]
        if stage == "blocked":
            if not blocked:
                raise Problem(400, "Add a reason before blocking this card.")
            resume = old["stage"] if old["stage"] in {"planned", "working"} else old["resume_stage"]
            if resume not in {"planned", "working"}:
                resume = "working"
        else:
            if blocked:
                raise Problem(400, "Only blocked cards have a reason.")
            resume = None
        if stage == "complete" and not body.summary:
            raise Problem(400, "Add a completion summary.")
        if stage != "complete" and body.summary:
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
            "SELECT true FROM memberships WHERE space_id=sys.current_space() AND id=$1",
            body.memberId,
        ):
            raise Problem(400, "Choose a current space member.")
        needs = body.needsReview
        reviewer = body.reviewUserId
        requested_at = old["review_requested_at"]
        requested_by = old["review_requested_by"]
        pending_reviewer = old["review_user_id"]
        reviewer_active = bool(
            pending_reviewer
            and await db.fetchval(
                "SELECT EXISTS(SELECT FROM memberships WHERE space_id=sys.current_space() AND user_id=$1)",
                pending_reviewer,
            )
        )
        admin = await db.fetchval(
            """SELECT true FROM memberships WHERE space_id=sys.current_space()
               AND user_id=$1 AND role IN ('owner','admin')""",
            self.user,
        )
        clearing = (not needs) or reviewer != pending_reviewer
        deciding = stage in {"complete", "dropped"}
        authorized_complete = (
            stage == "complete" and old["needs_review"] and pending_reviewer == self.user
        )
        if old["needs_review"] and reviewer_active:
            if pending_reviewer != self.user and (clearing or deciding):
                raise Problem(
                    403, "Only the named reviewer can decide, complete, or drop this reviewed card."
                )
            if pending_reviewer == self.user and clearing and not authorized_complete:
                raise Problem(403, "Only the named reviewer can clear or reassign this review.")
        elif old["needs_review"] and not reviewer_active and not admin and (clearing or deciding):
            raise Problem(
                403,
                "Only an owner or admin can recover a review whose reviewer has left.",
            )
        if authorized_complete:
            needs, reviewer = True, pending_reviewer
        if stage in {"complete", "dropped"}:
            needs, reviewer, requested_at, requested_by = False, None, None, None
            blocked, resume = "", None
        elif needs:
            if stage not in {"working", "blocked"}:
                raise Problem(400, "Request review only while this card is Working or Blocked.")
            if not reviewer or not await db.fetchval(
                "SELECT true FROM memberships WHERE space_id=sys.current_space() AND user_id=$1",
                reviewer,
            ):
                raise Problem(400, "Choose a current space member to review this card.")
            if not old["needs_review"] or old["review_user_id"] != reviewer:
                requested_at = await db.fetchval("SELECT now()")
                requested_by = self.user
        else:
            reviewer, requested_at, requested_by = None, None, None
        if stage == "dropped" and await db.fetchval(
            """SELECT true FROM board_links l JOIN board_cards c
            ON c.project_id=l.project_id AND c.number=l.child WHERE l.project_id=$1 AND l.parent=$2
            AND c.stage NOT IN ('complete','dropped')""",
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
                AND stage<>'dropped' AND ($4 OR stage='complete'))=cardinality($3)""",
                self.project,
                number,
                body.parents,
                stage in {"planned", "dropped"},
            )
            if not valid:
                raise Problem(
                    409,
                    "Check for missing, repeated or circular prerequisites. Finish them before advancing.",
                )
        if (
            old["stage"] == "planned"
            and stage == "working"
            and await db.fetchval(
                """SELECT true FROM board_links l JOIN board_cards p
                ON p.project_id=l.project_id AND p.number=l.parent
                WHERE l.project_id=$1 AND l.child=$2 AND p.stage<>'complete'""",
                self.project,
                number,
            )
        ):
            raise Problem(409, "Finish every prerequisite before starting this card.")
        live = await db.fetchval(
            """SELECT true FROM runs WHERE board_project_id=$1 AND board_number=$2
            AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL""",
            self.project,
            number,
        )
        if old["stage"] == "working" and stage == "planned" and live:
            raise Problem(409, "Wait for the live run to stop before moving this card back.")
        if body.startBot:
            expected = (await self.detail(number)).model_dump(
                exclude={
                    "number",
                    "comments",
                    "more",
                    "hasLiveRun",
                    "liveRunId",
                    "liveThreadId",
                    "assigneeUnavailable",
                    "reviewRequestedAt",
                    "reviewRequestedBy",
                    "resumeStage",
                }
            )
            submitted = body.model_dump(exclude={"startBot"})
            if submitted != expected:
                raise Problem(409, "Save changes before starting a bot.")
            await board_runs.request_work(self.work, self.project, old)
            return await self.detail(number)
        if not reporting or (stage == "blocked" and old["stage"] != "blocked"):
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
        summary = "" if stage == "dropped" else body.summary
        await db.execute(
            """UPDATE board_cards SET title=$3,body=$4,stage=$5,blocked=$6,summary=$7,
          member_id=$8,bot_id=$9,resume_stage=$10,needs_review=$11,review_user_id=$12,
          review_requested_at=$13,review_requested_by=$14,assignee_unavailable=false,
          revision=revision+1,updated_at=now()
          WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
            body.title,
            body.body,
            stage,
            blocked,
            summary,
            body.memberId,
            body.botId,
            resume,
            needs,
            reviewer,
            requested_at,
            requested_by,
        )
        await touch_project(self.work, self.project)
        return await self.detail(number)

    async def unblock(self, number: int, body: Unblock) -> CardView:
        await self.lock(write=True)
        db = self.work.connection
        old = await db.fetchrow(
            "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR NO KEY UPDATE",
            self.project,
            number,
        )
        if not old:
            raise Problem(404)
        if old["revision"] != body.revision:
            raise Problem(409, "This card changed. Reload it before saving.")
        if old["stage"] != "blocked" or old["resume_stage"] not in {"planned", "working"}:
            raise Problem(409, "This card is not blocked.")
        if old["resume_stage"] == "planned" and old["needs_review"]:
            raise Problem(409, "Resolve the pending review before returning this card to Planned.")
        if old["resume_stage"] == "working" and await db.fetchval(
            """SELECT true FROM board_links l JOIN board_cards p
               ON p.project_id=l.project_id AND p.number=l.parent
               WHERE l.project_id=$1 AND l.child=$2 AND p.stage<>'complete'""",
            self.project,
            number,
        ):
            raise Problem(
                409, "Finish every prerequisite before unblocking this card into Working."
            )
        await db.execute(
            """UPDATE board_cards SET stage=$3,blocked='',resume_stage=NULL,
              revision=revision+1,updated_at=now() WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
            old["resume_stage"],
        )
        await touch_project(self.work, self.project)
        return await self.detail(number)

    async def review(self, number: int, body: ReviewDecision) -> CardView:
        await self.lock(write=True)
        db = self.work.connection
        old = await db.fetchrow(
            "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR NO KEY UPDATE",
            self.project,
            number,
        )
        if not old:
            raise Problem(404)
        if old["revision"] != body.revision:
            raise Problem(409, "This card changed. Reload it before saving.")
        if not old["needs_review"] or old["review_user_id"] != self.user:
            raise Problem(403, "Only the named reviewer can decide this review.")
        await db.execute(
            """UPDATE board_cards SET needs_review=false,review_user_id=NULL,
              review_requested_at=NULL,review_requested_by=NULL,revision=revision+1,updated_at=now()
              WHERE project_id=$1 AND number=$2""",
            self.project,
            number,
        )
        if body.comment:
            await db.execute(
                """INSERT INTO board_comments(space_id,project_id,number,id,author,body)
                  VALUES(sys.current_space(),$1,$2,$3,$4,$5)""",
                self.project,
                number,
                uuid7(),
                self.user,
                body.comment,
            )
        await touch_project(self.work, self.project)
        return await self.detail(number)

    async def comment(self, number: int, body: Comment) -> CardView:
        project = await self.lock(write=True)
        if project["closed_at"] is not None:
            raise Problem(409, "This project is closed.")
        stage = await self.work.connection.fetchval(
            "SELECT stage FROM board_cards WHERE project_id=$1 AND number=$2",
            self.project,
            number,
        )
        if stage in {"complete", "dropped"}:
            raise Problem(409, "This card is in history.")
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
        await touch_project(self.work, self.project)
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
            if not boards_allowed(
                policy,
                await board.work.connection.fetchval(
                    "SELECT settings FROM spaces WHERE id=sys.current_space()"
                ),
            ):
                raise Problem(403)
            db = board.work.connection
            row = await db.fetchrow(
                "SELECT board_enabled,closed_at FROM projects WHERE id=$1 FOR UPDATE", project_id
            )
            if not row:
                raise Problem(404)
            if row["closed_at"] is not None:
                raise Problem(409, "This project is closed.")
            if body.enabled:
                await sync_builtins_if_changed(board.work, space_id, boards=True)
                if row["board_enabled"] is not True:
                    await db.execute(
                        "UPDATE projects SET board_enabled=true WHERE id=$1", project_id
                    )
                    await db.execute(
                        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                      VALUES($1,$2,'user',$3,'board.enabled','project',$4,'{}')""",
                        uuid7(),
                        space_id,
                        board.user,
                        project_id,
                    )
                return BoardSetting(enabled=True, cancelRuns=False)
            if row["board_enabled"] is False:
                return BoardSetting(enabled=False, cancelRuns=False)
            live = await db.fetchval(
                """SELECT count(*) FROM runs WHERE board_project_id=$1 AND board_number IS NOT NULL
                   AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL""",
                project_id,
            )
            if live and not body.cancelRuns:
                raise Problem(409, "Cancel live board runs before disabling this board.")
            await board_runs.revoke(board.work, project_id)
            await db.execute(
                """UPDATE board_events SET confirmed=false,confirmed_by=NULL WHERE source_id IN
                (SELECT id FROM board_sources WHERE project_id=$1)""",
                project_id,
            )
            await db.execute(
                """UPDATE board_sources SET automation_enabled=false,finish_merge=false,
                       review_bot=NULL,review_member=NULL WHERE project_id=$1""",
                project_id,
            )
            await db.execute("UPDATE projects SET board_enabled=false WHERE id=$1", project_id)
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                  VALUES($1,$2,'user',$3,'board.disabled','project',$4,'{}')""",
                uuid7(),
                space_id,
                board.user,
                project_id,
            )
            return BoardSetting(enabled=False, cancelRuns=body.cancelRuns)

    @router.get("")
    async def read(request: Request, space_id: UUID, project_id: UUID) -> BoardView:
        async with access(request, space_id, project_id) as board:
            if boards_allowed(
                policy,
                await board.work.connection.fetchval(
                    "SELECT settings FROM spaces WHERE id=sys.current_space()"
                )
                or "{}",
            ):
                await sync_builtins_if_changed(board.work, space_id, boards=True)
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

    @router.put(
        "/cards/{number:int}",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": CardEdit.model_json_schema(mode="serialization")}
                },
            }
        },
    )
    async def edit(request: Request, space_id: UUID, project_id: UUID, number: Number) -> CardView:
        async with access(request, space_id, project_id) as board:
            await board.lock(write=True)
            if not await board.work.connection.fetchval(
                "SELECT true FROM board_cards WHERE project_id=$1 AND number=$2",
                project_id,
                number,
            ):
                raise Problem(404)
            try:
                raw = await request.json()
            except (ValueError, UnicodeDecodeError) as exc:
                raise Problem(400, "Check the card fields and try again.") from exc
            if (
                isinstance(raw, dict)
                and isinstance(raw.get("stage"), str)
                and raw["stage"] in LEGACY
            ):
                raise Problem(400, LEGACY_STAGE)
            try:
                body = CardEdit.model_validate(raw)
            except ValidationError as exc:
                raise Problem(400, "Check the card fields and try again.") from exc
            require_stage(body.stage)
            return await board.edit(number, body)

    @router.post("/cards/{number:int}/comments")
    async def comment(
        request: Request, space_id: UUID, project_id: UUID, number: Number, body: Comment
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.comment(number, body)

    @router.post("/cards/{number:int}/unblock")
    async def unblock(
        request: Request, space_id: UUID, project_id: UUID, number: Number, body: Unblock
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.unblock(number, body)

    @router.post("/cards/{number:int}/review")
    async def decide(
        request: Request, space_id: UUID, project_id: UUID, number: Number, body: ReviewDecision
    ) -> CardView:
        async with access(request, space_id, project_id) as board:
            return await board.review(number, body)

    return router


def repositories_allowed(policy: Policy, settings: str) -> bool:
    return (
        boards_allowed(policy, settings)
        and policy.enabled("AllowGitHostEvents")
        and json.loads(settings).get("allow_git_host_events", True) is True
    )
