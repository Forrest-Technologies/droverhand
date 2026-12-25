"""Build message parts from authorized rows. Client-supplied labels are never trusted."""

import json
import unicodedata
from typing import Any
from uuid import UUID

import asyncpg
import regex
from pydantic import BaseModel, StrictInt

from drover.accounts.preferences import units
from drover.data import TenantWork
from drover.http import Problem

# Each is looked up while the conversation is locked. Well past the 20 skills a hosted bot may have.
MAX_REFERENCES = 50


class Reference(BaseModel):
    kind: str
    id: UUID
    start: StrictInt
    length: StrictInt


class Quote(BaseModel):
    threadId: UUID
    messageId: UUID


def excerpt(text: str) -> str:
    flat = " ".join(text.split())
    if units(flat) <= 280:
        return flat
    end = 0
    size = 0
    for match in regex.finditer(r"\X", flat):
        size += units(match.group())
        if size >= 280:
            break
        end = match.end()
    return flat[:end] + "…"


def direct_text(parts: list[dict[str, Any]]) -> str:
    """What the person wrote, with each mention and reference in their own words (ReadDirectText)."""
    said: list[str] = []
    for part in parts:
        kind = part.get("type")
        if kind == "text":
            said.append(str(part.get("text", "")))
        elif kind == "bot_mention":
            said.append(f"@{part.get('bot_name', '')}")
        elif kind == "skill_reference":
            said.append(f"@{part.get('name', '')}")
        elif kind == "thread_reference":
            said.append(f"@#{part.get('title', '')}")
        elif kind == "page_reference":
            said.append(str(part.get("title", "")))
    return "".join(said).strip()


def _name(part: dict[str, Any]) -> str:
    return str(part["bot_name"] if part["type"] == "bot_mention" else part["name"])


def written_text(parts: list[dict[str, Any]]) -> str:
    """The words a person edits, including their chosen @ names."""
    return "".join(
        p["text"] if p["type"] == "text" else "@" + _name(p)
        for p in parts
        if p["type"] in {"text", "skill_reference", "bot_mention"}
    )


_SKILL_NAMED = regex.compile(r"(?<![\w-])@([a-z0-9]+(?:-[a-z0-9]+)*)(?![\w-])")


def rewritten(
    parts: list[dict[str, Any]], text: str, refs: list[Reference] | None = None
) -> list[dict[str, Any]]:
    """A marked edit can retain a reference but never introduce one. Older clients only edited skills."""
    names: dict[tuple[str, str], list[dict[str, Any]]] = {}
    kept: list[dict[str, Any]] = []
    index = None
    for part in parts:
        if part["type"] in {"text", "skill_reference", "bot_mention"}:
            index = len(kept) if index is None else index
            if part["type"] == "skill_reference":
                names.setdefault(
                    ("skill", part["name"] if refs is None else part["skill_id"]), []
                ).append(part)
            elif part["type"] == "bot_mention":
                names.setdefault(("bot", part["bot_id"]), []).append(part)
        else:
            kept.append(part)
    said: list[dict[str, Any]] = []
    cursor = 0
    if refs is None:
        for match in _SKILL_NAMED.finditer(text) if names else ():
            skill = names.get(("skill", match[1]))
            if not skill:
                continue
            if match.start() > cursor:
                said.append({"type": "text", "text": text[cursor : match.start()]})
            said.append(skill.pop(0))
            cursor = match.end()
    elif refs:
        encoded = text.encode("utf-16-le")
        for ref in sorted(refs, key=lambda r: r.start):
            originals = names.get((ref.kind, str(ref.id)))
            start = ref.start * 2
            stop = start + ref.length * 2
            if (
                not originals
                or start < cursor
                or stop > len(encoded)
                or ref.length <= 0
                or encoded[start:stop] != ("@" + _name(originals[0])).encode("utf-16-le")
            ):
                raise Problem(400, "A reference does not match the message text.")
            if start > cursor:
                said.append({"type": "text", "text": encoded[cursor:start].decode("utf-16-le")})
            said.append(originals.pop(0))
            cursor = stop
        text = encoded[cursor:].decode("utf-16-le")
        cursor = 0
    if text[cursor:].strip() or (text[cursor:] and said):
        said.append({"type": "text", "text": text[cursor:]})
    index = index or 0
    return [*kept[:index], *said, *kept[index:]]


def _escape(text: str) -> str:
    flat = "".join(" " if unicodedata.category(c) in {"Cc", "Cf"} else c for c in text)
    return " ".join(flat.split()).replace("\\", "\\\\").replace('"', '\\"')


def _reading(rows: list[asyncpg.Record]) -> tuple[str, str | None, bool]:
    lines: list[str] = []
    cutoff = None
    remaining = 8000
    cut = False
    for row in rows:
        said = "\n".join(p["text"] for p in json.loads(row["parts"]) if p["type"] == "text").strip()
        if not said:
            continue
        speaker = "bot" if row["role"] == "assistant" or row["author_bot_id"] else "person"
        prefix = speaker + ': "'
        room = remaining - units(prefix) - 1 - int(bool(lines))
        escaped = _escape(said)
        if units(escaped) > room:
            cut = True
            room -= 6
            take = min(room, len(said))
            while take > 0:
                escaped = _escape(said[:take])
                overflow = units(escaped) - room
                if overflow <= 0:
                    break
                take -= overflow
            if take <= 0 or not escaped:
                break
        line = prefix + escaped + '"' + (" [cut]" if cut else "")
        remaining -= units(line) + int(bool(lines))
        lines.append(line)
        cutoff = str(row["id"])
        if cut:
            break
    return "\n".join(reversed(lines)), cutoff, cut


async def _skill(work: TenantWork, bot: UUID, skill: UUID) -> dict[str, object]:
    """The skill as it is now, kept with the message. A skill that is not on for this bot and one
    of another space get the same answer."""
    row = await work.connection.fetchrow(
        """SELECT s.name,s.document,s.trust FROM skills s JOIN bot_skills e ON e.skill_id=s.id
           WHERE s.id=$1 AND e.bot_id=$2""",
        skill,
        bot,
    )
    if row is None:
        raise Problem(400, "This bot does not have that skill.")
    return {
        "type": "skill_reference",
        "skill_id": str(skill),
        "name": row["name"],
        "document": row["document"],
        **({} if row["trust"] == "trusted" else {"untrusted": True}),
    }


async def _reference(work: TenantWork, bot: UUID, ref: Reference) -> dict[str, object]:
    db = work.connection
    if ref.kind == "skill":
        return await _skill(work, bot, ref.id)
    if ref.kind == "bot":
        name = await db.fetchval(
            "SELECT name FROM bots WHERE NOT is_chat_host AND id=$1 AND status='active'", ref.id
        )
        if not name:
            raise Problem(400, "You cannot mention a bot you cannot message.")
        return {"type": "bot_mention", "bot_id": str(ref.id), "bot_name": name}
    if ref.kind != "conversation":
        raise Problem(400, "A reference is a bot, a conversation or a skill.")
    title = await db.fetchval(
        """SELECT coalesce(nullif(trim(t.title),''),b.name,'A conversation')
       FROM threads t LEFT JOIN bots b ON t.bot_id=b.id WHERE t.id=$1""",
        ref.id,
    )
    if not title:
        raise Problem(400, "You cannot reference a conversation you cannot see.")
    rows = await db.fetch(
        """SELECT id,role,author_bot_id,parts FROM messages WHERE thread_id=$1
        AND position IS NOT NULL AND NOT withheld AND role IN ('assistant','user') AND shelved_at IS NULL
        ORDER BY position DESC LIMIT 200""",
        ref.id,
    )
    words, cutoff, cut = _reading(rows)
    return {
        "type": "thread_reference",
        "thread_id": str(ref.id),
        "title": title,
        "excerpt": words,
        "cutoff_message_id": cutoff,
        "cut": cut,
    }


async def _quote(work: TenantWork, thread: asyncpg.Record, quote: Quote) -> dict[str, object]:
    row = await work.connection.fetchrow(
        """SELECT m.*,CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS name,p.display_name FROM messages m JOIN threads t ON t.id=m.thread_id
        LEFT JOIN bots b ON b.id=coalesce(m.author_bot_id,$4) LEFT JOIN user_profiles p ON p.user_id=m.author_user_id
        WHERE m.id=$1 AND m.thread_id=$2 AND m.audience_user_id=$3 AND m.role IN ('user','assistant')
        AND NOT m.withheld AND m.position IS NOT NULL AND m.shelved_at IS NULL AND m.deleted_at IS NULL""",
        quote.messageId,
        thread["id"],
        thread["audience_user_id"],
        thread["bot_id"],
    )
    if quote.threadId != thread["id"] or not row:
        raise Problem(400, "This message cannot be replied to.")
    parts = json.loads(row["parts"])
    text = " ".join(p["text"] for p in parts if p["type"] == "text")
    if not text.strip():
        text = next(
            (p.get("name") or "picture" for p in parts if p["type"] in {"file", "image"}), ""
        )
    author = row["author_user_id"] if row["role"] == "user" else None
    label = (
        (row["name"] or "Bot")
        if row["role"] == "assistant"
        else (row["display_name"] or "Unknown person")
    )
    return {
        "type": "quote",
        "message_id": str(quote.messageId),
        "author_label": excerpt(label),
        "author_user_id": str(author) if author else None,
        "excerpt": excerpt(text),
    }


async def assemble(
    work: TenantWork,
    thread: asyncpg.Record,
    user: UUID,
    text: str,
    refs: list[Reference],
    quote: Quote | None,
    files: list[UUID],
) -> list[dict[str, object]]:
    parts = [] if not quote else [await _quote(work, thread, quote)]
    encoded = text.encode("utf-16-le")
    cursor = 0
    skills: dict[UUID, dict[str, object]] = {}
    for ref in sorted(refs, key=lambda r: r.start):
        start = ref.start * 2
        end = start + ref.length * 2
        if start < 0 or ref.length <= 0 or end > len(encoded):
            raise Problem(400, "A reference does not match the message text.")
        if start < cursor:
            raise Problem(400, "Two references overlap.")
        try:
            if start > cursor:
                parts.append({"type": "text", "text": encoded[cursor:start].decode("utf-16-le")})
            encoded[start:end].decode("utf-16-le")
        except UnicodeError as exc:
            raise Problem(400, "A reference does not match the message text.") from exc
        if ref.kind == "skill" and ref.id in skills:
            # The steps are kept once, however often the message names the skill.
            parts.append(skills[ref.id])
        else:
            part = await _reference(work, thread["bot_id"], ref)
            parts.append(part)
            if ref.kind == "skill":
                skills[ref.id] = {k: v for k, v in part.items() if k != "document"}
        cursor = end
    if cursor < len(encoded):
        parts.append({"type": "text", "text": encoded[cursor:].decode("utf-16-le")})
    if files:
        rows = await work.connection.fetch(
            """SELECT * FROM files WHERE id=ANY($1::uuid[]) AND thread_id=$2
            AND created_by_user_id=$3 AND message_id IS NULL AND audience_user_id=$4 ORDER BY id FOR UPDATE""",
            files,
            thread["id"],
            user,
            thread["audience_user_id"],
        )
        by_id = {r["id"]: r for r in rows}
        if len(rows) != len(files):
            raise Problem(
                400,
                "A file on this message is not one you attached in this conversation, or it was sent already. Attach it again.",
            )
        for file in files:
            r = by_id[file]
            image = r["content_type"].startswith("image/")
            part = {
                "type": "image" if image else "file",
                "name": r["name"],
                "file_id": str(file),
                "media_type": r["content_type"],
                "size": r["size"],
                "caption": r["reading_note"],
            }
            if image:
                part.update(width=r["width"], height=r["height"], alt_text=None)
            else:
                part["preview"] = r["preview"]
            parts.append(part)
    return parts
