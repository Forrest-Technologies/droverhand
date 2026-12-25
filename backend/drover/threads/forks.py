"""Copy a visible prefix into a private conversation without executable history."""

import json
from typing import Any

from drover.http import Problem
from drover.ids import uuid7
from drover.threads.service import _FIELDS, summary
from drover.threads.versions import Branch

_INSERT = """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,parent_id,role,
    author_user_id,author_bot_id,schedule_id,withheld,tainted,parts,model,created_at,edited_at)
    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)"""


async def fork(b: Branch) -> dict[str, object]:
    source, at = b.thread, b.message
    if at["position"] is None or at["shelved_at"] or at["role"] not in {"user", "assistant"}:
        raise Problem(404)
    db = b.work.connection
    if not await db.fetchval(
        "SELECT true FROM bots WHERE id=$1 AND status='active'", source["bot_id"]
    ):
        raise Problem(409, "This bot is paused or removed, so it cannot answer.")
    if at["run_id"] and await db.fetchval(
        "SELECT true FROM runs WHERE id=$1 AND status IN ('running','queued','waiting')",
        at["run_id"],
    ):
        raise Problem(
            409, "The bot is still writing this reply. Wait for it to finish, or stop it."
        )
    target = uuid7()
    user = b.service.user
    space = b.service.space
    await db.execute(
        """INSERT INTO threads(id,space_id,bot_id,owner_user_id,audience_user_id,
            origin,last_activity_at,is_main,model,model_connection_id,reasoning_effort,inherited_chat_taint)
            VALUES($1,$2,$3,$4,$4,'chat',$5,false,$6,$7,$8,
                CASE WHEN $2::uuid=$3::uuid THEN EXISTS (
                    SELECT FROM runs r JOIN messages m ON m.run_id=r.id
                    WHERE r.thread_id=$9 AND r.tainted AND m.shelved_at IS NULL
                      AND m.role='assistant' AND m.position<=$10
                ) OR $11::boolean ELSE false END)""",
        target,
        space,
        source["bot_id"],
        user,
        b.now,
        source["model"],
        source["model_connection_id"],
        source["reasoning_effort"],
        b.id,
        at["position"],
        source["inherited_chat_taint"],
    )
    title = source["title"]
    previous: dict[str, Any] | None = None
    parent = None
    position = 0
    batch: list[tuple[object, ...]] = []

    def append(record: dict[str, Any]) -> None:
        nonlocal parent, position
        message = uuid7()
        position += 1
        batch.append(
            (
                message,
                space,
                user,
                target,
                position,
                parent,
                record["role"],
                record["author_user_id"],
                record["author_bot_id"],
                record["schedule_id"],
                record["withheld"],
                record["tainted"],
                json.dumps(record["parts"]),
                record["model"],
                record["created_at"],
                record["edited_at"],
            )
        )
        parent = message

    last_run = None
    async for row in db.cursor(
        """SELECT * FROM messages WHERE thread_id=$1 AND shelved_at IS NULL
        AND role IN ('user','assistant') AND position<=greatest($2::int,(SELECT max(position)
            FROM messages WHERE thread_id=$1 AND run_id=$3 AND shelved_at IS NULL)) ORDER BY position""",
        b.id,
        at["position"],
        at["run_id"] if at["role"] == "assistant" else None,
        prefetch=64,
    ):
        parts = json.loads(row["parts"])
        if row["role"] == "user":
            last_run = None
            parts = [p for p in parts if p["type"] != "answer"]
            if title is None:
                title = next(
                    (p["text"].strip() for p in parts if p["type"] == "text" and p["text"].strip()),
                    None,
                )
        else:
            parts = [p for p in parts if p["type"] in {"text", "source", "image", "file", "quote"}]
        if not parts:
            continue
        if previous and last_run and last_run == row["run_id"] and row["role"] == "assistant":
            previous["parts"].extend(parts)
            previous["tainted"] |= row["tainted"]
            for field in ("model", "created_at", "edited_at"):
                previous[field] = row[field] or previous[field]
            continue
        if previous:
            append(previous)
        previous = dict(row)
        previous["parts"] = parts
        last_run = row["run_id"] if row["role"] == "assistant" else None
        if len(batch) >= 64:
            await db.executemany(_INSERT, batch)
            batch.clear()
    if previous is None:
        raise Problem(
            400, "There are no words or files up to this message to carry into a side chat."
        )
    append(previous)
    await db.executemany(_INSERT, batch)
    if title:
        clipped = title.encode("utf-16-le")[:160].decode("utf-16-le", errors="ignore")
        await db.execute(
            "UPDATE threads SET title=$2 WHERE id=$1", target, ("Fork of " + clipped).strip()
        )
    await db.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,'thread.forked','thread',$4,$5)""",
        uuid7(),
        space,
        user,
        target,
        json.dumps(
            {
                "bot_id": str(source["bot_id"]),
                "from": str(b.id),
                "at": str(at["id"]),
                "messages": position,
            }
        ),
    )
    created = await db.fetchrow(_FIELDS, target, None, None)
    if not created:
        raise RuntimeError("Missing private conversation")
    b.changed_thread = target
    return summary(created, created=True)
