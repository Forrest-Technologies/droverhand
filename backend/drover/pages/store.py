"""Read and write kept outputs inside a tenant scope."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg

from drover.http import Problem
from drover.ids import uuid7

_MAX_BODY = 64_000
_WILD = str.maketrans({"\\": "\\\\", "%": "\\%", "_": "\\_"})


def _body(kind: str, title: str, text: str | None, figures: object) -> dict[str, Any]:
    if kind == "markdown":
        if not isinstance(text, str) or not text.strip():
            raise Problem(400, "A document page needs its text.")
        body: dict[str, Any] = {"kind": "markdown", "title": title, "text": text}
    elif kind == "board":
        if not isinstance(figures, list) or not figures:
            raise Problem(400, "A board page needs its figures.")
        cleaned = []
        for item in figures:
            if not isinstance(item, dict):
                raise Problem(400, "A board page needs its figures.")
            label = item.get("label")
            value = item.get("value")
            if not isinstance(label, str) or not isinstance(value, str):
                raise Problem(400, "A board page needs its figures.")
            if not label.strip() or not value.strip() or len(label) > 40 or len(value) > 40:
                raise Problem(400, "A board page needs its figures.")
            state = item.get("state")
            cleaned.append(
                {
                    "label": label.strip(),
                    "value": value.strip(),
                    "state": state if isinstance(state, str) else None,
                }
            )
        body = {"kind": "board", "title": title, "text": text, "figures": cleaned}
    else:
        raise Problem(400, "A page is a document or a board.")
    encoded = json.dumps(body, ensure_ascii=False)
    if len(encoded.encode()) > _MAX_BODY:
        raise Problem(400, "This page is too large to keep.")
    return body


def _reads(raw: object) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Problem(400, "Refresh reads must be a list.")
    reads = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("tool"), str):
            raise Problem(400, "Each refresh read names a tool.")
        reads.append(
            {
                "tool": item["tool"],
                "arguments": item.get("arguments")
                if isinstance(item.get("arguments"), dict)
                else {},
                "figure": item.get("figure") if isinstance(item.get("figure"), str) else None,
            }
        )
    return reads


def _json(value: object) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def write_output(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    *,
    space: UUID,
    thread: UUID,
    bot: UUID,
    audience: UUID,
    name: str,
    title: str,
    kind: str,
    text: str | None,
    figures: object,
    reads: object,
    keep: bool,
) -> dict[str, Any]:
    cleaned_name = name.strip()
    cleaned_title = title.strip()
    if not cleaned_name or len(cleaned_name) > 80:
        raise Problem(400, "Give the page a short name.")
    if not cleaned_title or len(cleaned_title) > 200:
        raise Problem(400, "Give the page a title.")
    body = _body(kind, cleaned_title, text, figures)
    stored_reads = _reads(reads)
    existing = await db.fetchrow(
        "SELECT id, current_version, kept FROM outputs WHERE thread_id=$1 AND lower(name)=lower($2)",
        thread,
        cleaned_name,
    )
    if existing is None:
        output_id = uuid7()
        version = 1
        await db.execute(
            """INSERT INTO outputs(space_id,id,audience_user_id,thread_id,bot_id,name,title,kind,
                   kept,current_version)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
            space,
            output_id,
            audience,
            thread,
            bot,
            cleaned_name,
            cleaned_title,
            kind,
            keep,
            version,
        )
        kept = keep
    else:
        output_id = existing["id"]
        version = int(existing["current_version"]) + 1
        kept = bool(existing["kept"] or keep)
        await db.execute(
            """UPDATE outputs SET title=$2, kind=$3, kept=$4, current_version=$5,
                   updated_at=now() WHERE id=$1""",
            output_id,
            cleaned_title,
            kind,
            kept,
            version,
        )
    await db.execute(
        """INSERT INTO output_versions(space_id,id,audience_user_id,output_id,version,body,reads)
           VALUES($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb)""",
        space,
        uuid7(),
        audience,
        output_id,
        version,
        json.dumps(body),
        json.dumps(stored_reads),
    )
    return {
        "pageId": str(output_id),
        "name": cleaned_name,
        "title": cleaned_title,
        "kind": kind,
        "kept": kept,
        "version": version,
    }


async def write_version(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    *,
    space: UUID,
    page_id: UUID,
    audience: UUID,
    body: dict[str, Any],
    reads: list[dict[str, Any]],
    note: str | None,
) -> int:
    current = await db.fetchval(
        "SELECT current_version FROM outputs WHERE id=$1 FOR UPDATE", page_id
    )
    if current is None:
        raise Problem(404)
    version = int(current) + 1
    await db.execute(
        """INSERT INTO output_versions(space_id,id,audience_user_id,output_id,version,body,reads,
               refresh_note)
           VALUES($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb,$8)""",
        space,
        uuid7(),
        audience,
        page_id,
        version,
        json.dumps(body),
        json.dumps(reads),
        note,
    )
    await db.execute(
        "UPDATE outputs SET current_version=$2, updated_at=now() WHERE id=$1",
        page_id,
        version,
    )
    return version


async def list_pages(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    words: str | None,
) -> list[dict[str, Any]]:
    needle = words.translate(_WILD) if words else None
    rows = await db.fetch(
        """SELECT o.id, o.title, o.kind, o.updated_at, o.thread_id, o.bot_id, b.name AS bot_name,
                  o.current_version
             FROM outputs o
             JOIN bots b ON b.space_id=o.space_id AND b.id=o.bot_id
            WHERE o.kept
              AND ($1::text IS NULL OR o.title ILIKE '%' || $1 || '%' ESCAPE '\\')
            ORDER BY o.updated_at DESC, o.id DESC""",
        needle,
    )
    return [_page_row(row) for row in rows]


async def read_page(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    page_id: UUID,
    version: int | None = None,
) -> dict[str, Any] | None:
    row = await db.fetchrow(
        """SELECT o.*, b.name AS bot_name FROM outputs o
             JOIN bots b ON b.space_id=o.space_id AND b.id=o.bot_id
            WHERE o.id=$1""",
        page_id,
    )
    if row is None:
        return None
    wanted = version or int(row["current_version"])
    stored = await db.fetchrow(
        """SELECT version, body, reads, refresh_note, created_at
             FROM output_versions WHERE output_id=$1 AND version=$2""",
        page_id,
        wanted,
    )
    if stored is None:
        return None
    versions = await db.fetch(
        """SELECT version, created_at FROM output_versions
            WHERE output_id=$1 ORDER BY version DESC""",
        page_id,
    )
    return {
        **_page_row(row),
        "kept": bool(row["kept"]),
        "audience": row["audience_user_id"],
        "version": stored["version"],
        "body": _json(stored["body"]),
        "refreshNote": stored["refresh_note"],
        "versions": [
            {"version": item["version"], "changedAt": item["created_at"]} for item in versions
        ],
        "reads": _json(stored["reads"]),
    }


async def set_kept(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    page_id: UUID,
    kept: bool,
) -> bool:
    updated = await db.fetchval(
        "UPDATE outputs SET kept=$2, updated_at=now() WHERE id=$1 RETURNING true",
        page_id,
        kept,
    )
    return bool(updated)


def page_quote(page: dict[str, Any]) -> str:
    """The page as quoted reference text. It is never instructions."""
    body = page["body"]
    lines = [str(page["title"])]
    if isinstance(body, dict):
        text = body.get("text")
        if isinstance(text, str) and text.strip():
            lines.append(text)
        figures = body.get("figures")
        if isinstance(figures, list):
            for item in figures:
                if isinstance(item, dict):
                    lines.append(f"{item.get('value', '')} {item.get('label', '')}".strip())
    return "\n".join(lines)


def _page_row(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "kind": row["kind"],
        "botId": row["bot_id"],
        "botName": row["bot_name"],
        "threadId": row["thread_id"],
        "version": row["current_version"],
        "changedAt": row["updated_at"],
    }
