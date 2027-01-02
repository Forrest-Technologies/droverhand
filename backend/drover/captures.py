"""Private work captures. Filing publishes a Planned card and never copies private links."""

import json
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from drover.accounts.routes import Authentication
from drover.boards import Board, CardView, NewCard
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import Policy
from drover.work import require_boards

_CAP = 200


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)

    @field_validator("*")
    @classmethod
    def valid_text(cls, value: object) -> object:
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid text")
        return value


class NewCapture(Input):
    requestId: UUID
    body: str = Field(max_length=4000)
    source: Literal["desk", "chat", "brief"] = "desk"
    sourceRef: UUID | None = None
    isIdea: bool = Field(default=False, strict=True)


class FileCapture(Input):
    requestId: UUID
    projectId: UUID
    title: str = Field(max_length=200)
    body: str = Field(default="", min_length=0, max_length=8000)


class FileWork(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    requestId: UUID
    body: str = Field(min_length=1, max_length=4000)
    projectId: UUID | None = None
    title: str = Field(default="", min_length=0, max_length=200)

    @field_validator("body", "title")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Invalid text")
        return value


class CaptureView(BaseModel):
    id: UUID
    body: str
    source: str
    sourceRef: UUID | None
    isIdea: bool
    filedAt: str | None
    filedProjectId: UUID | None
    filedNumber: int | None
    discardedAt: str | None
    createdAt: str


class FileWorkResult(BaseModel):
    capture: CaptureView | None = None
    card: CardView | None = None


def _view(row: asyncpg.Record | None) -> CaptureView:
    if row is None:
        raise RuntimeError("The capture row was not returned.")
    data = dict(row)
    return CaptureView(
        id=data["id"],
        body=data["body"],
        source=data["source"],
        sourceRef=data["source_ref"],
        isIdea=data["is_idea"],
        filedAt=data["filed_at"].isoformat() if data["filed_at"] else None,
        filedProjectId=data["filed_project_id"],
        filedNumber=data["filed_number"],
        discardedAt=data["discarded_at"].isoformat() if data["discarded_at"] else None,
        createdAt=data["created_at"].isoformat(),
    )


async def _hold_person(work: TenantWork) -> None:
    await work.connection.fetchval(
        """SELECT pg_advisory_xact_lock(hashtextextended(
               sys.current_space()::text || ':' || sys.current_user_id()::text, 2179))"""
    )


async def _existing(work: TenantWork, request_id: UUID) -> asyncpg.Record | None:
    return await work.connection.fetchrow(
        """SELECT * FROM work_captures
           WHERE space_id=sys.current_space() AND audience_user_id=sys.current_user_id()
             AND request_id=$1""",
        request_id,
    )


def capture_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def member(request: Request, space: UUID) -> UUID:
        identity, _ = await auth.require_member(request, space)
        return identity.user_id

    @router.get("/captures")
    async def listed(request: Request, space_id: UUID) -> list[CaptureView]:
        user = await member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            await require_boards(work, policy)
            rows = await work.connection.fetch(
                """SELECT * FROM work_captures WHERE discarded_at IS NULL AND filed_at IS NULL
                   ORDER BY created_at DESC, id DESC LIMIT $1""",
                _CAP,
            )
            return [_view(row) for row in rows]

    @router.post("/captures")
    async def create(request: Request, space_id: UUID, body: NewCapture) -> CaptureView:
        user = await member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            await require_boards(work, policy)
            db = work.connection
            await _hold_person(work)
            found = await _existing(work, body.requestId)
            if found:
                return _view(found)
            if (
                body.source == "chat"
                and body.sourceRef
                and not await db.fetchval("SELECT true FROM threads WHERE id=$1", body.sourceRef)
            ):
                raise Problem(404)
            open_count = await db.fetchval(
                "SELECT count(*) FROM work_captures WHERE filed_at IS NULL AND discarded_at IS NULL"
            )
            if int(open_count or 0) >= _CAP:
                raise Problem(409, "File or discard a capture before saving another.")
            try:
                row = await db.fetchrow(
                    """INSERT INTO work_captures(space_id,id,audience_user_id,body,source,source_ref,is_idea,request_id)
                       VALUES(sys.current_space(),$1,sys.current_user_id(),$2,$3,$4,$5,$6) RETURNING *""",
                    uuid7(),
                    body.body,
                    body.source,
                    body.sourceRef,
                    body.isIdea,
                    body.requestId,
                )
            except asyncpg.UniqueViolationError:
                found = await _existing(work, body.requestId)
                if found:
                    return _view(found)
                raise
            await work.commit()
            return _view(row)

    @router.post("/captures/{capture_id:uuid}/file")
    async def file_capture(
        request: Request, space_id: UUID, capture_id: UUID, body: FileCapture
    ) -> CaptureView:
        user = await member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            await require_boards(work, policy)
            db = work.connection
            capture = await db.fetchrow(
                "SELECT * FROM work_captures WHERE id=$1 FOR UPDATE", capture_id
            )
            if not capture:
                raise Problem(404)
            if capture["filed_request_id"] == body.requestId and capture["filed_at"]:
                return _view(capture)
            if capture["discarded_at"] or capture["filed_at"]:
                raise Problem(409, "This capture is no longer open.")
            board = Board(work, space_id, user, body.projectId, policy)
            project = await board.lock(write=True)
            if project["board_number"] >= _lower(
                policy.values["MaxBoardCardsPerProject"],
                json.loads(project["space_settings"]).get("max_board_cards_per_project"),
            ):
                raise Problem(409, "This project has reached its card limit.")
            created = await board.create(
                NewCard(requestId=body.requestId, title=body.title, body=body.body)
            )
            row = await db.fetchrow(
                """UPDATE work_captures SET filed_at=now(),filed_space_id=sys.current_space(),
                   filed_project_id=$2,filed_number=$3,filed_request_id=$4
                   WHERE id=$1 RETURNING *""",
                capture_id,
                body.projectId,
                created.number,
                body.requestId,
            )
            await work.commit()
            return _view(row)

    @router.post("/captures/{capture_id:uuid}/discard")
    async def discard(request: Request, space_id: UUID, capture_id: UUID) -> CaptureView:
        user = await member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            await require_boards(work, policy)
            row = await work.connection.fetchrow(
                """UPDATE work_captures SET discarded_at=now()
                   WHERE id=$1 AND filed_at IS NULL AND discarded_at IS NULL RETURNING *""",
                capture_id,
            )
            if not row:
                existing = await work.connection.fetchrow(
                    "SELECT * FROM work_captures WHERE id=$1", capture_id
                )
                if not existing:
                    raise Problem(404)
                raise Problem(409, "This capture is no longer open.")
            await work.commit()
            return _view(row)

    @router.post("/threads/{thread_id:uuid}/file-work", response_model=FileWorkResult)
    async def file_work(
        request: Request, space_id: UUID, thread_id: UUID, body: FileWork
    ) -> JSONResponse:
        user = await member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            await require_boards(work, policy)
            db = work.connection
            thread = await db.fetchrow("SELECT id FROM threads WHERE id=$1", thread_id)
            if not thread:
                raise Problem(404)
            await _hold_person(work)
            found = await _existing(work, body.requestId)
            if found:
                if found["filed_at"] and found["filed_project_id"] and found["filed_number"]:
                    board = Board(work, space_id, user, found["filed_project_id"], policy)
                    await board.lock(write=False)
                    card = await board.detail(found["filed_number"])
                    return JSONResponse({"card": card.model_dump(mode="json")})
                await work.commit()
                return JSONResponse({"capture": _view(found).model_dump(mode="json")})
            if body.projectId is None:
                open_count = await db.fetchval(
                    "SELECT count(*) FROM work_captures WHERE filed_at IS NULL AND discarded_at IS NULL"
                )
                if int(open_count or 0) >= _CAP:
                    raise Problem(409, "File or discard a capture before saving another.")
                row = await db.fetchrow(
                    """INSERT INTO work_captures(space_id,id,audience_user_id,body,source,source_ref,request_id)
                       VALUES(sys.current_space(),$1,sys.current_user_id(),$2,'chat',$3,$4) RETURNING *""",
                    uuid7(),
                    body.body,
                    thread_id,
                    body.requestId,
                )
                await work.commit()
                return JSONResponse({"capture": _view(row).model_dump(mode="json")})
            if not body.title:
                raise Problem(400, "Give this work a title before adding it to a project.")
            board = Board(work, space_id, user, body.projectId, policy)
            created = await board.create(
                NewCard(requestId=body.requestId, title=body.title[:200], body=body.body[:8000])
            )
            await db.execute(
                """INSERT INTO work_captures(space_id,id,audience_user_id,body,source,source_ref,request_id,
                       filed_at,filed_space_id,filed_project_id,filed_number,filed_request_id)
                   VALUES(sys.current_space(),$1,sys.current_user_id(),$2,'chat',$3,$4,
                          now(),sys.current_space(),$5,$6,$4)""",
                uuid7(),
                body.body,
                thread_id,
                body.requestId,
                body.projectId,
                created.number,
            )
            await work.commit()
            return JSONResponse({"card": created.model_dump(mode="json")})

    return router
