"""Keep subscriptions user-scoped and load message details only after device checks."""

import json
from uuid import UUID

import asyncpg
import regex

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7
from drover.push.channel import Channel, subscription
from drover.skills import proposals

_WORDS = {
    "run.finished": "finished.",
    "run.failed": "could not finish. Open the conversation to see why.",
    "approval.waiting": "is waiting for you to approve a step.",
    "secret_input.waiting": "needs a value typed on the screen.",
    "outreach.message": "has something for you.",
}
# These need more than a yes, so a notification offers no button for them.
_ANSWERED_ON_ITS_CARD = {"computer_handover", "computer_ask_secret"} | {
    name.replace(".", "_") for name in proposals.NAMES
}


def preview(raw: str) -> str | None:
    text = "\n".join(p["text"] for p in json.loads(raw) if p["type"] == "text" and p.get("text"))
    clean = " ".join(regex.sub(r"[\u202a-\u202e\u2066-\u2069]", "", text[:3840]).split())
    if not clean:
        return None
    units = 0
    out: list[str] = []
    for match in regex.finditer(r"\X", clean):
        item = match.group()
        units += len(item.encode("utf-16-le")) // 2
        if units > 479 or len(out) >= 240:
            return "".join(out).rstrip() + "…"
        out.append(item)
    return clean


class Devices:
    def __init__(self, pool: DatabasePool, user: UUID) -> None:
        self.pool = pool
        self.user = user
        self.scope = TenantScope(pool.raw_pool, TenantContext(user_id=user))

    def tenant(self, space: UUID) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(space, self.user))

    async def set_device(
        self, endpoint: str, key: str, secret: str, previous: str | None = None
    ) -> None:
        try:
            subscription(endpoint, key, secret)
        except ValueError:
            raise Problem(400, "This is not a push subscription the server can use.") from None
        async with self.scope.begin() as work:
            db = work.connection
            await db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                f"push-subscriptions:{self.user}",
            )
            if previous is not None and not await db.fetchval(
                "DELETE FROM push_subscriptions WHERE user_id=$1 AND endpoint=$2 RETURNING id",
                self.user,
                previous,
            ):
                raise Problem(404)
            await db.execute(
                """INSERT INTO push_subscriptions(id,user_id,endpoint,public_key,auth_secret,created_at)
                VALUES($1,$2,$3,$4,$5,clock_timestamp()) ON CONFLICT(user_id,endpoint) DO UPDATE
                SET public_key=excluded.public_key,auth_secret=excluded.auth_secret""",
                uuid7(),
                self.user,
                endpoint,
                key,
                secret,
            )
            await db.execute(
                """DELETE FROM push_subscriptions WHERE id IN
                (SELECT id FROM push_subscriptions WHERE user_id=$1 ORDER BY created_at DESC,id DESC OFFSET 10)""",
                self.user,
            )
            await work.commit()

    async def remove(self, endpoint: str, snapshot: asyncpg.Record | None = None) -> None:
        async with self.scope.begin() as work:
            await work.connection.execute(
                """DELETE FROM push_subscriptions WHERE user_id=$1 AND endpoint=$2
                AND ($3::uuid IS NULL OR (id=$3 AND public_key=$4 AND auth_secret=$5))""",
                self.user,
                endpoint,
                snapshot["id"] if snapshot else None,
                snapshot["public_key"] if snapshot else None,
                snapshot["auth_secret"] if snapshot else None,
            )
            await work.commit()

    async def focus(
        self, endpoint: str, tab: UUID, active: bool, thread: UUID | None = None
    ) -> None:
        if not 0 < len(endpoint) <= 2048:
            raise Problem(400)
        scopes = (
            (self.tenant(space) for space in await self._member_spaces())
            if active and thread is not None
            else (self.scope,)
        )
        for scope in scopes:
            async with scope.begin() as work:
                # For an active thread, check membership and thread RLS in the write's snapshot.
                allowed = await work.connection.fetchval(
                    """WITH access AS (
                           SELECT NOT $4::boolean OR $5::uuid IS NULL OR EXISTS (
                               SELECT FROM threads t
                               JOIN memberships m ON m.space_id=t.space_id AND m.user_id=$1
                               WHERE t.id=$5
                           ) AS allowed
                       ), update_focus AS (
                           UPDATE push_subscriptions SET
                               focused_tab=CASE WHEN $4 THEN $3::uuid END,
                               focused_until=CASE WHEN $4 THEN now() + interval '30 seconds' END,
                               focused_thread_id=CASE WHEN $4 THEN $5::uuid END
                           WHERE user_id=$1 AND endpoint=$2 AND (SELECT allowed FROM access)
                           AND ($4 OR (focused_tab=$3 AND ($5 IS NULL OR focused_thread_id=$5)))
                       )
                       SELECT allowed FROM access""",
                    self.user,
                    endpoint,
                    tab,
                    active,
                    thread,
                )
                if allowed:
                    await work.commit()
                    return
        raise Problem(404)

    async def find(self, endpoint: str) -> asyncpg.Record | None:
        if not 0 < len(endpoint) <= 2048:
            return None
        async with self.scope.begin() as work:
            return await work.connection.fetchrow(
                "SELECT * FROM push_subscriptions WHERE user_id=$1 AND endpoint=$2",
                self.user,
                endpoint,
            )

    async def notify(self, space: UUID, bot: UUID, value: bool | None) -> dict[str, bool]:
        async with self.tenant(space).begin() as work:
            db = work.connection
            if not await db.fetchval("SELECT true FROM bots WHERE NOT is_chat_host AND id=$1", bot):
                raise Problem(404)
            if value is None:
                value = bool(
                    await db.fetchval(
                        "SELECT NOT EXISTS(SELECT 1 FROM bot_push_mutes WHERE bot_id=$1 AND audience_user_id=$2)",
                        bot,
                        self.user,
                    )
                )
            elif value:
                await db.execute(
                    "DELETE FROM bot_push_mutes WHERE bot_id=$1 AND audience_user_id=$2",
                    bot,
                    self.user,
                )
            else:
                await db.execute(
                    "INSERT INTO bot_push_mutes(space_id,bot_id,audience_user_id,muted_at) VALUES($1,$2,$3,now()) ON CONFLICT DO NOTHING",
                    space,
                    bot,
                    self.user,
                )
            await work.commit()
            return {"notifies": value}

    async def wake(
        self, endpoint: str | None, kind: str, thread: UUID, intended: UUID | None
    ) -> dict[str, object]:
        registered = endpoint is not None
        if endpoint is not None and not await self.find(endpoint.strip()):
            raise Problem(403)
        if (registered or intended is not None) and intended != self.user:
            raise Problem(409)
        if kind not in _WORDS:
            raise Problem(404)
        for space in await self._member_spaces():
            result = await self.wake_text(space, kind, thread, registered)
            if result:
                return result
        raise Problem(404)

    async def _member_spaces(self) -> list[UUID]:
        async with self.scope.begin() as work:
            rows = await work.connection.fetch(
                "SELECT space_id FROM memberships WHERE user_id=$1", self.user
            )
        return [row["space_id"] for row in rows]

    async def wake_text(
        self, space: UUID, kind: str, thread: UUID, registered: bool, run: UUID | None = None
    ) -> dict[str, object] | None:
        async with self.tenant(space).begin() as work:
            db = work.connection
            info = await db.fetchrow(
                """SELECT t.bot_id,t.is_main,t.title,b.name,NOT EXISTS
                (SELECT FROM bot_push_mutes WHERE bot_id=b.id AND audience_user_id=$2) AS enabled
                FROM threads t JOIN bots b ON b.id=t.bot_id JOIN memberships m ON m.space_id=t.space_id AND m.user_id=$2
                WHERE t.id=$1""",
                thread,
                self.user,
            )
            if not info:
                return None
            reply = approval = None
            if registered and info["enabled"] and kind == "run.finished":
                reply = await db.fetchrow(
                    """SELECT id,created_at,parts FROM messages WHERE thread_id=$1 AND role='assistant'
                    AND ($2::uuid IS NULL OR run_id=$2
                         -- A quiet routine's report stands outside its run's own conversation.
                         OR (run_id IS NULL AND schedule_id IS NOT NULL
                             AND NOT EXISTS(SELECT FROM runs WHERE id=$2 AND thread_id=$1)))
                    AND position IS NOT NULL AND shelved_at IS NULL AND NOT withheld AND deleted_at IS NULL
                    ORDER BY position DESC,created_at DESC,id DESC LIMIT 1""",
                    thread,
                    run,
                )
            if registered and info["enabled"] and kind == "approval.waiting":
                calls = await db.fetch(
                    """SELECT c.id,c.tool_name,coalesce(t.title,c.tool_name) AS title FROM tool_calls c
                    JOIN tools t ON t.id=c.tool_id WHERE c.thread_id=$1 AND c.status='pending_approval' AND ($2::uuid IS NULL OR c.run_id=$2) LIMIT 2""",
                    thread,
                    run,
                )
                if len(calls) == 1 and (
                    calls[0]["tool_name"].replace(".", "_") not in _ANSWERED_ON_ITS_CARD
                ):
                    approval = calls[0]
            return {
                "body": f"{info['name']} {_WORDS[kind]}",
                "botId": info["bot_id"],
                "threadId": thread,
                "isMain": info["is_main"],
                "spaceId": space,
                "botName": info["name"],
                "replyText": preview(reply["parts"]) if reply else None,
                "conversationTitle": info["title"] if registered else None,
                "replyMessageId": reply["id"] if reply else None,
                "replyCreatedAt": reply["created_at"] if reply else None,
                "notifies": info["enabled"],
                "needsApproval": kind == "approval.waiting",
                "approvalId": approval["id"] if approval else None,
                "approvalTool": approval["title"] if approval else None,
            }

    async def send(self, channel: Channel, device: asyncpg.Record, kind: str, thread: UUID) -> int:
        result = await channel.send(
            device["endpoint"], device["public_key"], device["auth_secret"], self.user, kind, thread
        )
        if result == 410:
            await self.remove(device["endpoint"], device)
        return result
