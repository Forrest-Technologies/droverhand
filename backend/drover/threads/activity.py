"""Conversation windows, reactions, context boundaries and historical tool events."""

import logging
from typing import Annotated
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Query, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.runs.contracts import RunEvent, UserSignal
from drover.runs.signals import signal_users
from drover.threads.service import HANDOFF_READ_ONLY, Threads

_LOG = logging.getLogger(__name__)
_TOOLS = [
    "tool.requested",
    "tool.approval_requested",
    "tool.approved",
    "tool.denied",
    "tool.started",
    "tool.output",
    "tool.completed",
    "delegation.started",
    "delegation.completed",
]
_BELOW = [
    *_TOOLS,
    "message.completed",
    "run.queued",
    "run.started",
    "run.waiting",
    "run.completed",
    "run.failed",
    "run.cancelled",
]
_KEYS = ["love", "good", "bad", "laugh", "emphasis", "question"]


async def reactions(
    work: TenantWork, ids: list[UUID], user: UUID
) -> dict[UUID, list[dict[str, object]]]:
    result: dict[UUID, list[dict[str, object]]] = {}
    if ids:
        rows = await work.connection.fetch(
            """SELECT message_id,key,count(*) total,coalesce(bool_or(reactor_user_id=$2),false) mine
           FROM message_reactions WHERE message_id=ANY($1::uuid[]) AND key=ANY($3::text[])
           GROUP BY message_id,key ORDER BY array_position($3::text[],key::text)""",
            ids,
            user,
            _KEYS,
        )
        for row in rows:
            result.setdefault(row["message_id"], []).append(
                {"key": row["key"], "count": row["total"], "mine": row["mine"]}
            )
    return result


async def react(
    service: Threads, thread: UUID, message: UUID, key: str | None, add: bool
) -> list[dict[str, object]]:
    if key is not None and key not in _KEYS:
        raise Problem(400, "A reaction key is one of: " + ", ".join(_KEYS) + ".")
    async with service.scope.begin() as work:
        db = work.connection
        row = await db.fetchrow(
            "SELECT * FROM messages WHERE thread_id=$1 AND id=$2 FOR UPDATE", thread, message
        )
        if not row:
            raise Problem(404)
        if not key:
            return (await reactions(work, [message], service.user)).get(message, [])
        if not row["position"] or row["shelved_at"] or row["deleted_at"] or row["withheld"]:
            raise Problem(409, "This message cannot take a reaction now.")
        remove = {"good": "bad", "bad": "good"}.get(key) if add else key
        if remove:
            await db.execute(
                "DELETE FROM message_reactions WHERE message_id=$1 AND reactor_user_id=$2 AND key=$3",
                message,
                service.user,
                remove,
            )
        if add:
            await db.execute(
                """INSERT INTO message_reactions(id,space_id,audience_user_id,thread_id,message_id,reactor_user_id,key)
                VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING""",
                uuid4(),
                service.space,
                row["audience_user_id"],
                thread,
                message,
                service.user,
                key,
            )
        found = (await reactions(work, [message], service.user)).get(message, [])
        recipients = (
            [row["audience_user_id"]]
            if row["audience_user_id"].int
            else [
                r["user_id"]
                for r in await db.fetch(
                    "SELECT user_id FROM memberships WHERE space_id=$1", service.space
                )
            ]
        )
        await signal_users(
            work,
            service.space,
            recipients,
            UserSignal(kind="message.changed", threadId=thread, messageId=message),
        )
        await work.commit()
    return found


async def context(service: Threads, thread: UUID, *, clear: bool) -> dict[str, object]:
    async with service.scope.begin() as work:
        db = work.connection
        row = await db.fetchrow("SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread)
        if not row:
            raise Problem(404)
        if row["owner_user_id"] != service.user:
            raise Problem(403)
        if row["origin"] in {"delegation", "initiative"}:
            raise Problem(409, HANDOFF_READ_ONLY)
        if await db.fetchval(
            "SELECT true FROM runs WHERE thread_id=$1 AND status IN ('queued','running','waiting')",
            thread,
        ):
            raise Problem(409, "The bot is working. Try again when it finishes.")
        await db.execute(
            """UPDATE threads SET context_from_position=CASE WHEN $2 THEN
            (SELECT max(position) FROM messages WHERE thread_id=$1 AND shelved_at IS NULL) END,
            summary=CASE WHEN NOT $2 THEN summary END,
            summary_updated_at=CASE WHEN NOT $2 THEN summary_updated_at END,
            summary_through_position=CASE WHEN NOT $2 THEN summary_through_position END,
            starts_from_summary=starts_from_summary AND NOT $2 WHERE id=$1""",
            thread,
            clear,
        )
        await db.execute(
            "DELETE FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2", thread, row["bot_id"]
        )
        changed = await service.read(work, thread)
        await signal_users(
            work,
            service.space,
            [service.user],
            UserSignal(kind="thread.changed", threadId=thread),
        )
        await work.commit()
    changed["attention"] = None
    return changed


async def _want_summary(work: TenantWork, thread: UUID) -> None:
    """Keep this conversation's summary up from now on. The summary is still read when it fails."""
    try:
        await work.connection.execute(
            """UPDATE threads SET summary_wanted_at=now() WHERE id=$1 AND is_main
                AND (summary_wanted_at IS NULL OR summary_wanted_at<now()-interval '1 day')""",
            thread,
        )
        await work.commit()
    except asyncpg.PostgresError as error:
        _LOG.warning("Could not mark a summary as wanted: %s", type(error).__name__)


def activity_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}")
    path = "/messages/{message_id:uuid}/reactions"

    async def service(request: Request, space: UUID) -> Threads:
        identity, _ = await auth.require_member(request, space)
        return Threads(pool, space, identity.user_id)

    @router.get(path)
    async def get(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID
    ) -> list[dict[str, object]]:
        return await react(await service(request, space_id), thread_id, message_id, None, False)

    @router.put(path + "/{key}")
    async def put(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID, key: str
    ) -> list[dict[str, object]]:
        return await react(await service(request, space_id), thread_id, message_id, key, True)

    @router.delete(path + "/{key}")
    async def delete(
        request: Request, space_id: UUID, thread_id: UUID, message_id: UUID, key: str
    ) -> list[dict[str, object]]:
        return await react(await service(request, space_id), thread_id, message_id, key, False)

    @router.post("/context/clear")
    async def clear(request: Request, space_id: UUID, thread_id: UUID) -> dict[str, object]:
        return await context(await service(request, space_id), thread_id, clear=True)

    @router.post("/context/restore")
    async def restore(request: Request, space_id: UUID, thread_id: UUID) -> dict[str, object]:
        return await context(await service(request, space_id), thread_id, clear=False)

    @router.get("/summary")
    async def running_summary(
        request: Request, space_id: UUID, thread_id: UUID
    ) -> dict[str, object]:
        threads = await service(request, space_id)
        async with threads.scope.begin() as work:
            row = await work.connection.fetchrow(
                """SELECT is_main,summary,summary_through_position,summary_updated_at,
                    is_main AND coalesce(summary_wanted_at<now()-interval '1 day',true) AS unmarked
                    FROM threads WHERE id=$1""",
                thread_id,
            )
            if not row:
                raise Problem(404)
            if row["unmarked"]:
                await _want_summary(work, thread_id)
            has_summary = row["is_main"] and row["summary"] is not None
            return {
                "text": row["summary"] if has_summary else None,
                "messagesCovered": (row["summary_through_position"] or 0) if has_summary else 0,
                "updatedAt": row["summary_updated_at"] if has_summary else None,
                "serverWrites": policy.enabled("AllowConversationSummaries"),
            }

    @router.get("/messages/page")
    async def page(
        request: Request,
        space_id: UUID,
        thread_id: UUID,
        before: UUID | None = None,
        from_id: Annotated[UUID | None, Query(alias="from")] = None,
        around: UUID | None = None,
        limit: int = 50,
        exchanges: bool = False,
    ) -> dict[str, object]:
        threads = await service(request, space_id)
        if sum(i is not None for i in (before, from_id, around)) > 1:
            raise Problem(400, "Ask for a page by one of before, from, and around.")
        if limit < 1:
            raise Problem(400, "Ask for at least one message.")
        return await threads.page(
            thread_id,
            before=before,
            from_id=from_id,
            around=around,
            limit=min(limit, 200),
            exchanges=exchanges,
        )

    @router.get("/tool-events")
    async def events(
        request: Request, space_id: UUID, thread_id: UUID, runs: str | None = None
    ) -> list[RunEvent]:
        threads = await service(request, space_id)
        try:
            selected = (
                None if runs is None else {UUID(v.strip()) for v in runs.split(",") if v.strip()}
            )
            if selected and (len(selected) > 100 or UUID(int=0) in selected):
                raise ValueError
        except ValueError as exc:
            raise Problem(400, "runs is a comma-separated list of at most 100 run ids.") from exc
        async with threads.scope.begin() as work:
            origin = await work.connection.fetchval(
                "SELECT origin FROM threads WHERE id=$1", thread_id
            )
            if not origin:
                raise Problem(404)
            # The runs go to the event index as one array: joined run by run, every run probed every
            # month's partition. $5 holds every type in $4, so asking for it first drops nothing.
            rows = await work.connection.fetch(
                """WITH RECURSIVE tree AS (
              SELECT id, id AS anchor FROM runs WHERE thread_id=$1 AND
              ($2 OR (id=root_run_id AND ($3::uuid[] IS NULL OR id=ANY($3::uuid[]))))
              UNION SELECT r.id,t.anchor FROM runs r JOIN tree t ON r.parent_run_id=t.id)
              SELECT e.seq,e.run_id,e.type,e.data,e.created_at FROM tree JOIN run_events e ON e.run_id=tree.id
              WHERE e.run_id=ANY(ARRAY(SELECT id FROM tree)) AND e.type=ANY($5::text[]) AND e.type=ANY(CASE WHEN tree.id=tree.anchor THEN $4::text[] ELSE $5::text[] END)
              ORDER BY e.root_run_id,e.seq""",
                thread_id,
                origin == "delegation",
                None if selected is None else list(selected),
                _TOOLS,
                _BELOW,
            )
            return [
                RunEvent(
                    seq=r["seq"],
                    runId=r["run_id"],
                    type=r["type"],
                    data=r["data"],
                    createdAt=r["created_at"],
                )
                for r in rows
            ]

    return router
