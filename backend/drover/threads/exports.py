"""Read exportable fields in short transactions and stream outside the pool."""

import json
import re
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.redaction import redact
from drover.threads.parts import direct_text
from drover.threads.service import Threads

_OUTCOMES = {
    "completed": "succeeded",
    "failed": "failed",
    "denied": "denied",
    "interrupted": "interrupted",
    "pending_approval": "awaiting_approval",
    "claimed": "awaiting_approval",
    "approved": "running",
    "running": "running",
}
_WORDS = {
    "denied": "declined",
    "awaiting_approval": "waiting for approval",
    "running": "still running",
    "unknown": "outcome not known",
}
_PAGE = 200
_PLACED = """
SELECT id,
       position,
       role,
       created_at,
       withheld,
       schedule_id,
       (SELECT COALESCE(jsonb_agg(
           CASE item.p->>'type'
             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
             WHEN 'skill_reference' THEN jsonb_build_object('type', 'skill_reference', 'name', item.p->'name')
             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
           END
           ORDER BY item.ord), '[]'::jsonb)
        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
        WHERE item.p->>'type' IN ('text', 'skill_reference', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
FROM messages
WHERE thread_id = $1
  AND position IS NOT NULL
  AND shelved_at IS NULL
  AND role IN ('user', 'assistant')
  AND position > $2
ORDER BY position
LIMIT $3
"""
_PENDING = """
SELECT id,
       position,
       role,
       created_at,
       withheld,
       schedule_id,
       (SELECT COALESCE(jsonb_agg(
           CASE item.p->>'type'
             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
             WHEN 'skill_reference' THEN jsonb_build_object('type', 'skill_reference', 'name', item.p->'name')
             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
           END
           ORDER BY item.ord), '[]'::jsonb)
        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
        WHERE item.p->>'type' IN ('text', 'skill_reference', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
FROM messages
WHERE thread_id = $1
  AND position IS NULL
  AND shelved_at IS NULL
  AND role IN ('user', 'assistant')
  AND ($2::timestamptz IS NULL OR (created_at,id)>($2,$4::uuid))
ORDER BY created_at,id
LIMIT $3
"""


async def _messages(service: Threads, thread: UUID) -> AsyncIterator[dict[str, Any]]:
    for pending in (False, True):
        position = 0
        created = last = None
        while True:
            async with service.scope.begin() as work:
                db = work.connection
                if not await db.fetchval(
                    """SELECT true FROM memberships m JOIN threads t ON m.space_id=t.space_id
                    WHERE t.id=$1 AND m.user_id=$2""",
                    thread,
                    service.user,
                ):
                    raise PermissionError("Conversation access changed during the export")
                rows = (
                    await db.fetch(_PENDING, thread, created, _PAGE, last)
                    if pending
                    else await db.fetch(_PLACED, thread, position, _PAGE)
                )
                parsed = [(r, json.loads(r["parts_json"])) for r in rows]
                ids = {
                    UUID(p["tool_call_id"])
                    for _, parts in parsed
                    for p in parts
                    if p.get("tool_call_id")
                }
                calls = (
                    {
                        str(c["id"]): c
                        for c in await db.fetch(
                            """SELECT id,tool_name,status,is_error,
                      CASE WHEN tool_name IN ('conversation.show','conversation_show') AND status='completed'
                      AND NOT is_error THEN result->>'fallback' END AS fallback
                      FROM tool_calls WHERE thread_id=$1 AND id=ANY($2::uuid[])""",
                            thread,
                            list(ids),
                        )
                    }
                    if ids
                    else {}
                )
                missing = [str(key) for key in ids if str(key) not in calls]
                errors = (
                    {
                        r["call_id"]: r["failed"]
                        for r in await db.fetch(
                            """SELECT p->>'tool_call_id' AS call_id,
                    (p->>'is_error')::boolean AS failed FROM messages CROSS JOIN LATERAL jsonb_array_elements(parts) p
                    WHERE thread_id=$1 AND role='tool' AND shelved_at IS NULL AND p->>'type'='tool_result'
                    AND p->>'tool_call_id'=ANY($2::text[])""",
                            thread,
                            missing,
                        )
                    }
                    if missing
                    else {}
                )
            for row, parts in parsed:
                text = (
                    direct_text(parts)
                    if row["role"] == "user"
                    else "\n\n".join(
                        p["text"]
                        for p in parts
                        if p["type"] == "text" and (p["text"] or "").strip()
                    )
                )
                attachments = []
                tools = []
                quoted = next((p for p in parts if p["type"] == "quote"), None)
                if quoted:
                    text = f"> {quoted['author_label']}: {quoted['excerpt']}\n\n{text}"
                for part in parts:
                    if part["type"] in {"image", "file"}:
                        name = part.get("name") or ("picture" if part["type"] == "image" else "")
                        attachments.append(
                            {
                                "name": redact(name),
                                "mediaType": part.get("media_type") or "",
                                "size": part.get("size") or 0,
                            }
                        )
                    if part["type"] == "tool_call" and (key := part.get("tool_call_id")):
                        call = calls.get(key)
                        outcome = "unknown"
                        if call:
                            outcome = _OUTCOMES.get(call["status"], "unknown")
                            if outcome == "succeeded" and call["is_error"]:
                                outcome = "failed"
                        elif key in errors:
                            outcome = "failed" if errors[key] else "succeeded"
                        tool = {
                            "name": redact(
                                call["tool_name"] if call else part.get("tool_name") or ""
                            ),
                            "outcome": outcome,
                        }
                        if call and call["fallback"]:
                            tool["cardFallback"] = redact(call["fallback"])
                        tools.append(tool)
                if text or attachments or tools:
                    yield {
                        "position": row["position"],
                        "role": row["role"],
                        "createdAt": row["created_at"].isoformat(),
                        "text": redact(text),
                        "toolCalls": tools,
                        "attachments": attachments,
                        "pending": pending,
                        "withheld": row["withheld"],
                        "sentBySchedule": row["schedule_id"] is not None,
                    }
            if len(rows) < _PAGE:
                break
            position, created, last = rows[-1]["position"], rows[-1]["created_at"], rows[-1]["id"]


def _safe(text: str) -> str:
    # Escape active Markdown and raw HTML, including reference images and relative links.
    return re.sub(r"([\\`*_\[\]<>#|~!])", r"\\\1", text)


def _inline(text: str) -> str:
    return _safe(" ".join(text.splitlines()))


def _time(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _size(value: int) -> str:
    if value < 1024:
        return "1 byte" if value == 1 else f"{value} bytes"
    scale, unit = (1024, "KB") if value < 1048576 else (1048576, "MB")
    return f"{value / scale:.1f}".removesuffix(".0") + " " + unit


def _markdown(message: dict[str, Any], bot: str) -> str:
    speaker = "Person" if message["role"] == "user" else bot
    lines = [f"\n## {speaker}, {_time(message['createdAt'])}\n\n"]
    if message["sentBySchedule"]:
        lines.append("_Sent by a routine._\n\n")
    if message["withheld"]:
        lines.append(f"_A rule of {bot} kept this message from the bot._\n\n")
    if message["pending"]:
        lines.append(f"_Waiting for {bot} to take it._\n\n")
    if message["text"]:
        lines.append(_safe(message["text"].rstrip()) + "\n\n")
    if calls := message["toolCalls"]:
        lines.append("Tools used:\n\n")
        for call in calls:
            name = " ".join(call["name"].splitlines()).replace("`", "'")
            lines.append(f"- `{name}`: {_WORDS.get(call['outcome'], call['outcome'])}\n")
        lines.append("\n")
        for call in calls:
            if plain := call.get("cardFallback"):
                lines.append(_safe(plain) + "\n\n")
    if files := message["attachments"]:
        lines.append("Files:\n\n")
        for file in files:
            lines.append(
                f"- {_inline(file['name'])} ({_inline(file['mediaType'])}, {_size(file['size'])})\n"
            )
        lines.append("\n")
    return "".join(lines)


async def _write(
    service: Threads, thread: UUID, header: dict[str, Any], as_json: bool
) -> AsyncIterator[str]:
    bot = _inline(header["botName"])
    if as_json:
        yield json.dumps(header)[:-1] + ',"messages":['
    else:
        if header["botId"] == str(service.space):
            yield f"# {bot}\n\n"
        else:
            yield f"# Conversation with {bot}\n\n"
            if header["title"]:
                yield _inline(header["title"]) + "\n\n"
        yield f"Saved {_time(header['exportedAt'])}. Export format version 1.\n"
    comma = ""
    async for message in _messages(service, thread):
        yield comma + json.dumps(message) if as_json else _markdown(message, bot)
        comma = ","
    if as_json:
        yield "]}"


def export_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads")
    active: Counter[UUID] = Counter()

    @router.get("/{thread_id:uuid}/export")
    async def export(
        request: Request, space_id: UUID, thread_id: UUID, format: str = "markdown"
    ) -> StreamingResponse:
        identity, _ = await auth.require_member(request, space_id)
        if format not in {"markdown", "json"}:
            raise Problem(400, "format is 'markdown' or 'json'.")
        user = identity.user_id
        service = Threads(pool, space_id, user)
        async with service.scope.begin() as work:
            row = await work.connection.fetchrow(
                """SELECT t.bot_id,CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS name,t.title,t.is_main,t.audience_user_id
                FROM threads t LEFT JOIN bots b ON b.id=t.bot_id WHERE t.id=$1""",
                thread_id,
            )
            if not row:
                raise Problem(404)
        now = datetime.now(UTC)
        name = redact(row["name"] or "Bot")
        header = {
            "version": 1,
            "threadId": str(thread_id),
            "botId": str(row["bot_id"]),
            "botName": name,
            "title": redact(row["title"]) if row["title"] else row["title"],
            "isMain": row["is_main"],
            "isShared": row["audience_user_id"].int == 0,
            "exportedAt": now.isoformat(),
        }
        as_json = format == "json"
        safe_name = "".join(c for c in name if c.isalnum() or c in " -_").strip() or "DroverHand"
        filename = f"{safe_name} conversation {now:%Y-%m-%d}.{'json' if as_json else 'md'}"
        ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_")

        class Download(StreamingResponse):
            async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                if active.total() >= 8 or active[user] >= 2:
                    raise Problem(
                        429, "Too many conversation exports are running at once. Try again shortly."
                    )
                active[user] += 1
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    active[user] -= 1
                    if not active[user]:
                        del active[user]

        return Download(
            _write(service, thread_id, header, as_json),
            media_type="application/json; charset=utf-8" if as_json else "text/markdown",
            headers={
                "content-disposition": f"""attachment; filename="{ascii_name}"; filename*=UTF-8''{quote(filename)}""",
                "cache-control": "no-store",
            },
        )

    return router
