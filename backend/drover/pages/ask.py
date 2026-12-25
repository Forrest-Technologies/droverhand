"""Open a side chat whose first run has the page as quoted reference material."""

from __future__ import annotations

import json
from uuid import UUID

from drover.data import DatabasePool
from drover.http import Problem
from drover.ids import uuid7
from drover.pages.store import page_quote, read_page
from drover.threads.service import Threads


async def ask_about(
    pool: DatabasePool, space: UUID, user: UUID, page_id: UUID, text: str | None
) -> dict[str, UUID]:
    threads = Threads(pool, space, user)
    async with threads.scope.begin() as work:
        page = await read_page(work.connection, page_id)
    if page is None:
        raise Problem(404)
    opened = await threads.create(page["botId"], main=False, title=page["title"])
    thread_id = UUID(str(opened["id"]))
    words = (text or "").strip() or "About this page."
    if len(words.encode("utf-16-le")) > 200000:
        raise Problem(400, "Write a message of up to 100000 characters.")
    parts = [
        {
            "type": "page_reference",
            "page_id": str(page_id),
            "title": page["title"],
            "version": page["version"],
            "excerpt": page_quote(page),
        },
        {"type": "text", "text": words},
    ]
    async with threads.scope.begin() as work:
        row = await work.connection.fetchrow(
            "SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread_id
        )
        if row is None:
            raise Problem(404)
        message = uuid7()
        await work.connection.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                   author_user_id,parts,steers)
               VALUES($1,$2,$3,$4,1,'user',$5,$6,false)""",
            message,
            space,
            row["audience_user_id"],
            thread_id,
            user,
            json.dumps(parts),
        )
        run = await threads.queue(work, row, message)
        await work.commit()
    return {"threadId": thread_id, "runId": run}
