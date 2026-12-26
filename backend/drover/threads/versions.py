"""Transactional conversation branches. A visible position has at most one message."""

import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.runs.contracts import UserSignal
from drover.runs.repository import Runs
from drover.runs.signals import signal_users
from drover.threads.parts import Reference, rewritten, written_text
from drover.threads.service import HANDOFF_READ_ONLY, Threads, message_view

_INVALID = "Write a message of up to 100000 characters."


class Edit(BaseModel):
    text: str | None = None
    references: list[Reference] | None = None

    def apply(self, original: list[dict[str, object]]) -> list[dict[str, object]]:
        return rewritten(original, self.text or "", self.references)


def _mentioned(parts: list[dict[str, object]]) -> list[UUID]:
    return [UUID(str(p["bot_id"])) for p in parts if p["type"] == "bot_mention"]


class Change(Edit):
    was: str | None = None


@dataclass(slots=True)
class Branch:
    service: Threads
    work: TenantWork
    thread: asyncpg.Record
    message: asyncpg.Record
    now: datetime
    run: UUID | None = None
    changed_thread: UUID | None = None

    @property
    def id(self) -> UUID:
        return UUID(str(self.thread["id"]))

    async def idle(self, *, version: bool = False) -> None:
        if await self.work.connection.fetchval(
            """SELECT true FROM runs WHERE thread_id=$1
            AND status IN ('queued','running','waiting')""",
            self.id,
        ):
            raise Problem(
                409,
                "The bot is still working in this conversation. Wait for it to finish, or stop it."
                if version
                else "The bot is working. Try again when it finishes.",
            )

    def authorize(self) -> None:
        msg = self.message
        if msg["role"] == "user":
            owner = msg["author_user_id"]
        elif msg["run_id"] is not None:
            owner = msg["principal_user_id"]
        elif msg["role"] == "assistant" and not any(
            p["type"] == "handoff" for p in json.loads(msg["parts"])
        ):
            owner = msg["audience_user_id"]
        else:
            owner = None
        if owner != self.service.user:
            raise Problem(403)

    async def touch(self, position: int | None) -> None:
        db = self.work.connection
        await db.execute("UPDATE threads SET last_activity_at=$2 WHERE id=$1", self.id, self.now)
        if position is not None:
            await db.execute(
                """UPDATE threads SET summary=NULL,summary_through_position=NULL,summary_updated_at=NULL,
             starts_from_summary=false WHERE id=$1 AND summary_through_position>=$2""",
                self.id,
                position,
            )
            await db.execute(
                "DELETE FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2",
                self.id,
                self.thread["bot_id"],
            )

    async def shelve(self, position: int) -> None:
        await self.work.connection.execute(
            """UPDATE messages SET shelved_at=$3 WHERE thread_id=$1 AND
             position>=$2 AND shelved_at IS NULL""",
            self.id,
            position,
            self.now,
        )

    async def restore_branch(self, first: UUID) -> None:
        db = self.work.connection
        # Index children once. A deleted ancestor can still have visible descendants.
        rows = await db.fetch(
            """SELECT id,parent_id,shelved_at,deleted_at FROM messages
            WHERE thread_id=$1 AND position IS NOT NULL AND shelved_at IS NOT NULL""",
            self.id,
        )
        children: dict[UUID, list[asyncpg.Record]] = defaultdict(list)
        for row in rows:
            children[row["parent_id"]].append(row)
        chain = [first]
        visited = {first}
        while True:
            pending = list(children[chain[-1]])
            best = None
            while pending:
                node = pending.pop()
                if node["id"] in visited:
                    raise Problem(409, "This conversation has a circular message history.")
                visited.add(node["id"])
                if node["deleted_at"]:
                    pending.extend(children[node["id"]])
                elif best is None or (node["shelved_at"], node["id"]) > (
                    best["shelved_at"],
                    best["id"],
                ):
                    best = node
            if best is None:
                break
            chain.append(best["id"])
        await db.execute(
            """UPDATE messages SET shelved_at=NULL WHERE thread_id=$1
            AND id=ANY($2::uuid[]) AND deleted_at IS NULL""",
            self.id,
            chain,
        )

    async def show(self) -> None:
        msg = self.message
        if msg["position"] is None or msg["deleted_at"]:
            raise Problem(404)
        if not msg["shelved_at"]:
            return
        if await self.work.connection.fetchval(
            """WITH RECURSIVE ancestors AS (
            SELECT id,parent_id,shelved_at,deleted_at FROM messages WHERE id=$1 AND thread_id=$2
            UNION SELECT m.id,m.parent_id,m.shelved_at,m.deleted_at FROM messages m
            JOIN ancestors a ON m.id=a.parent_id WHERE a.deleted_at IS NOT NULL AND m.thread_id=$2)
            SELECT true FROM ancestors WHERE deleted_at IS NULL AND shelved_at IS NOT NULL""",
            msg["parent_id"],
            self.id,
        ):
            raise Problem(
                400, "This version follows a message that is not shown. Show that message first."
            )
        await self.idle(version=True)
        await self.shelve(msg["position"])
        await self.restore_branch(msg["id"])
        await self.touch(msg["position"])

    async def start(self, edit: Edit | None) -> asyncpg.Record:
        db = self.work.connection
        msg = self.message
        if (
            msg["role"] != ("user" if edit else "assistant")
            or msg["position"] is None
            or msg["shelved_at"]
        ):
            raise Problem(404)
        if edit is None:
            # A routine's report follows a person's message only by chance.
            previous = (
                await db.fetchrow(
                    """SELECT * FROM messages WHERE thread_id=$1 AND role='user'
              AND position<$2 AND shelved_at IS NULL ORDER BY position DESC LIMIT 1""",
                    self.id,
                    msg["position"],
                )
                if msg["schedule_id"] is None
                else None
            )
            if previous is None:
                raise Problem(
                    400,
                    "This reply answers no message of a person, so there is nothing to answer again.",
                )
            msg = previous
        if msg["author_user_id"] != self.service.user:
            raise Problem(403)
        await self.idle(version=True)
        parts = edit.apply(json.loads(msg["parts"])) if edit else []
        if not await db.fetchval(
            """SELECT true FROM bots WHERE id=$1 AND status='active'
            AND NOT EXISTS (SELECT 1 FROM unnest($2::uuid[]) AS target(id) WHERE NOT EXISTS
              (SELECT 1 FROM bots b WHERE b.id=target.id AND NOT b.is_chat_host AND b.status='active'))""",
            self.thread["bot_id"],
            _mentioned(parts),
        ):
            raise Problem(409, "This bot is paused or removed, so it cannot answer.")
        position = msg["position"]
        cut = position if edit else position + 1
        await self.shelve(cut)
        await self.touch(cut)
        await db.execute(
            """UPDATE threads SET context_from_position=nullif($2::int-1,0)
            WHERE id=$1 AND context_from_position>=$2""",
            self.id,
            position,
        )
        if edit:
            text = edit.text or ""
            if len(text.encode("utf-16-le")) > 200000 or not parts:
                raise Problem(400, _INVALID)
            created = await db.fetchrow(
                """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                author_user_id,parts,steers,parent_id) VALUES($1,$2,$3,$4,$5,'user',$6,$7,false,$8) RETURNING *""",
                uuid7(),
                self.service.space,
                msg["audience_user_id"],
                self.id,
                position,
                self.service.user,
                json.dumps(parts),
                msg["parent_id"],
            )
            if not created:
                raise RuntimeError("The edited version was not written")
            msg = created
        self.run = await self.service.queue(self.work, self.thread, msg["id"])
        return msg

    async def reply_group(self) -> list[asyncpg.Record]:
        msg = self.message
        if msg["shelved_at"] or msg["deleted_at"] or msg["role"] == "system":
            raise Problem(404)
        self.authorize()
        if msg["position"] is None:
            return [msg]
        await self.idle()
        if msg["role"] == "user" or not msg["run_id"]:
            return [msg]
        rows = await self.work.connection.fetch(
            """SELECT * FROM messages WHERE thread_id=$1 AND run_id=$2
              AND position IS NOT NULL AND shelved_at IS NULL AND role IN ('assistant','tool') ORDER BY position""",
            self.id,
            msg["run_id"],
        )
        return rows if any(row["id"] == msg["id"] for row in rows) else [msg]

    async def change(self, body: Change) -> dict[str, object]:
        text = body.text or ""
        if not text.strip() or len(text.encode("utf-16-le")) > 200000:
            raise Problem(400, _INVALID)
        msg = self.message
        if msg["role"] == "user" and msg["position"] is not None and not msg["shelved_at"]:
            self.authorize()
            raise Problem(
                400,
                "A message that was sent cannot be changed in place. Edit it and send it again, or write a new one.",
            )
        group = await self.reply_group()
        for target in reversed(group):
            parts = json.loads(target["parts"])
            words = written_text(parts)
            if target["role"] == "user" or (
                target["role"] == "assistant" and any(p["type"] == "text" for p in parts)
            ):
                break
        else:
            raise Problem(400, "This reply has no text to change.")
        if body.was is not None and words != body.was:
            raise Problem(409, "The text changed in the meantime.")
        changed = body.apply(parts)
        updated = await self.work.connection.fetchrow(
            """UPDATE messages SET parts=$2,edited_at=$3 WHERE id=$1
            AND NOT EXISTS (SELECT 1 FROM unnest($4::uuid[]) AS target(id) WHERE NOT EXISTS
              (SELECT 1 FROM bots b WHERE b.id=target.id AND NOT b.is_chat_host AND b.status='active'))
            RETURNING *""",
            target["id"],
            json.dumps(changed),
            self.now,
            _mentioned(changed),
        )
        if not updated:
            raise Problem(409, "This bot is paused or removed, so it cannot answer.")
        await self.touch(target["position"])
        return message_view(updated)

    async def move(self, ids: list[UUID], position: int, delta: int) -> None:
        db = self.work.connection
        # Move through the negative range so the partial unique index never sees a collision.
        await db.execute(
            """WITH RECURSIVE chain AS (
            SELECT id,1 AS places FROM messages WHERE thread_id=$1 AND id=ANY($2::uuid[])
              AND (parent_id IS NULL OR NOT (parent_id=ANY($2)))
            UNION ALL SELECT c.id,chain.places+CASE WHEN c.id=ANY($2) THEN 1 ELSE 0 END
              FROM messages c JOIN chain ON c.parent_id=chain.id WHERE c.thread_id=$1)
            UPDATE messages m SET position=-(m.position+$3::int*chain.places)
              FROM chain WHERE m.id=chain.id AND NOT (m.id=ANY($2)) AND m.position IS NOT NULL""",
            self.id,
            ids,
            1 if delta > 0 else -1,
        )
        await db.execute(
            "UPDATE messages SET position=-position WHERE thread_id=$1 AND position<0", self.id
        )
        await db.execute(
            """UPDATE threads SET context_from_position=nullif(greatest(0,context_from_position+$3),0)
            WHERE id=$1 AND context_from_position>=$2""",
            self.id,
            position,
            delta,
        )

    async def delete(self) -> dict[str, object]:
        db = self.work.connection
        group = await self.reply_group()
        first = group[0]
        position = first["position"]
        ids = [item["id"] for item in group]
        alternate = None
        if position is not None:
            alternate = await db.fetchval(
                """SELECT id FROM messages WHERE thread_id=$1 AND position IS NOT NULL
              AND deleted_at IS NULL AND parent_id IS NOT DISTINCT FROM $2::uuid AND id<>$3
              ORDER BY created_at DESC,id DESC LIMIT 1""",
                self.id,
                first["parent_id"],
                first["id"],
            )
            if alternate:
                await self.shelve(position)
        await db.execute(
            "UPDATE messages SET deleted_at=$2,shelved_at=$2 WHERE id=ANY($1::uuid[])",
            ids,
            self.now,
        )
        if alternate:
            await self.restore_branch(alternate)
        elif position is not None:
            count = sum(
                item["position"] <= (self.thread["context_from_position"] or 0) for item in group
            )
            await self.move(ids, position, -count)
        await self.touch(position)
        return {
            "ids": ids,
            "undoUntil": self.now + timedelta(minutes=10) if position is not None else None,
        }

    async def undo(self) -> None:
        db = self.work.connection
        stamp = self.message["deleted_at"]
        if stamp is None or self.message["position"] is None:
            raise Problem(404)
        self.authorize()
        if stamp + timedelta(minutes=10) < self.now:
            raise Problem(409, "It was deleted too long ago to put back.")
        if self.thread["last_activity_at"] != stamp:
            raise Problem(
                409, "The conversation moved on after the delete, so it cannot be put back."
            )
        await self.idle()
        rows = await db.fetch(
            "SELECT id,position,parent_id FROM messages WHERE thread_id=$1 AND deleted_at=$2 ORDER BY position",
            self.id,
            stamp,
        )
        first = rows[0]
        position = first["position"]
        if await db.fetchval(
            """SELECT true FROM messages WHERE thread_id=$1 AND position=$2
              AND shelved_at IS NULL AND parent_id IS NOT DISTINCT FROM $3::uuid""",
            self.id,
            position,
            first["parent_id"],
        ):
            await self.shelve(position)
            await db.execute(
                "UPDATE messages SET deleted_at=NULL WHERE thread_id=$1 AND deleted_at=$2",
                self.id,
                stamp,
            )
            await self.restore_branch(first["id"])
        else:
            await self.move([r["id"] for r in rows], position, len(rows))
            await db.execute(
                "UPDATE messages SET deleted_at=NULL,shelved_at=NULL WHERE thread_id=$1 AND deleted_at=$2",
                self.id,
                stamp,
            )
        await self.touch(position)


def version_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    async def identify(space_id: UUID, thread_id: UUID, message_id: UUID) -> None:
        if not (space_id.int and thread_id.int and message_id.int):
            raise Problem(404)

    router = APIRouter(
        dependencies=[Depends(identify)],
        prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}/messages/{message_id:uuid}",
    )

    @asynccontextmanager
    async def branch(request: Request) -> AsyncIterator[Branch]:
        space = request.path_params["space_id"]
        thread = request.path_params["thread_id"]
        identity, _ = await auth.require_member(request, space)
        service = Threads(pool, space, identity.user_id)
        async with service.scope.begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread
            )
            msg = await work.connection.fetchrow(
                """SELECT m.*,r.principal_user_id,clock_timestamp() AS moment FROM messages m
                LEFT JOIN runs r ON m.run_id=r.id WHERE m.id=$1 AND m.thread_id=$2 FOR UPDATE OF m""",
                request.path_params["message_id"],
                thread,
            )
            if not row or not msg:
                raise Problem(404)
            if row["origin"] in {"delegation", "initiative"}:
                raise Problem(409, HANDOFF_READ_ONLY)
            current = Branch(service, work, row, msg, msg["moment"])
            yield current
            await signal_users(
                work,
                space,
                [identity.user_id],
                UserSignal(
                    kind="thread.changed",
                    threadId=current.changed_thread or thread,
                    runId=current.run,
                ),
            )
            await work.commit()

    async def start(request: Request, response: Response, body: Edit | None) -> dict[str, object]:
        async with branch(request) as b:
            message = await b.start(body)
            if b.run is None:
                raise RuntimeError("Missing queued run")
            run = await Runs.read(b.work, b.service.user, b.run)
        response.headers["location"] = f"/api/spaces/{b.service.space}/runs/{b.run}"
        return {
            "message": message_view(message),
            "run": run,
        }

    @router.post("/fork", status_code=201)
    async def copy_thread(request: Request, response: Response) -> dict[str, object]:
        from drover.threads.forks import fork

        async with branch(request) as b:
            view = await fork(b)
        response.headers["location"] = f"/api/spaces/{b.service.space}/threads/{view['id']}"
        return view

    @router.post("/edit", status_code=202)
    async def edit(request: Request, response: Response, body: Edit) -> dict[str, object]:
        return await start(request, response, body)

    @router.post("/regenerate", status_code=202)
    async def regenerate(request: Request, response: Response) -> dict[str, object]:
        return await start(request, response, None)

    @router.post("/show", status_code=204)
    async def show(request: Request) -> None:
        async with branch(request) as b:
            await b.show()

    @router.post("/restore", status_code=204)
    async def restore(request: Request) -> None:
        async with branch(request) as b:
            await b.undo()

    @router.delete("")
    async def remove(request: Request) -> dict[str, object]:
        async with branch(request) as b:
            return await b.delete()

    @router.put("")
    async def change(request: Request, body: Change) -> dict[str, object]:
        async with branch(request) as b:
            return await b.change(body)

    return router
