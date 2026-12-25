"""Conversation files found by name, beside the messages of a search.

Row-level security keeps each file to the people who can read its conversation. Only the newest
version of a series is listed. What a file says is not searched.
"""

from typing import Any

_FIRST = 10
_MORE = 50

_FOUND = """
WITH visible AS (
    SELECT f.id, f.name, f.size, f.created_at, f.thread_id, f.message_id, f.series_id,
           t.bot_id, CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS bot_name,
           (t.is_main AND t.owner_user_id = sys.current_user_id()) AS in_main_conversation,
           row_number() OVER (
               PARTITION BY f.series_id ORDER BY f.version DESC, f.created_at DESC, f.id DESC
           ) AS place
      FROM files f
      JOIN threads t ON t.space_id = f.space_id AND t.id = f.thread_id
      JOIN bots b ON b.space_id = t.space_id AND b.id = t.bot_id
     WHERE f.message_id IS NOT NULL AND f.thread_id IS NOT NULL
       AND f.name ILIKE $1
       AND t.archived_at IS NULL
       AND b.status <> 'removed'
       AND (NOT $2 OR t.owner_user_id = sys.current_user_id())
       AND ($3::uuid[] IS NULL OR t.bot_id = ANY ($3::uuid[]))
       AND ($4::uuid IS NULL OR t.project_id = $4::uuid)
       AND ($5::uuid IS NULL OR f.thread_id = $5::uuid)
       AND ($6::timestamptz IS NULL OR f.created_at >= $6)
       AND ($7::timestamptz IS NULL OR f.created_at <= $7)
       AND ($8::text IS NULL
            OR ($8 = 'user' AND f.created_by_user_id IS NOT NULL)
            OR ($8 = 'assistant' AND f.created_by_bot_id IS NOT NULL))
)
SELECT counted.total, page.*
  FROM (SELECT count(*) AS total FROM visible WHERE place = 1) AS counted
  LEFT JOIN (
        SELECT * FROM visible WHERE place = 1
         ORDER BY name, id OFFSET $9 LIMIT $10
  ) AS page ON true
 ORDER BY name, id
"""


def _pattern(words: str) -> str:
    escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _files(
    db: Any,
    words: str,
    filters: tuple[object, ...],
    skip: int,
    take: int,
    wait: float,
) -> dict[str, object]:
    rows = await db.fetch(_FOUND, _pattern(words), *filters, skip, take, timeout=wait)
    return {
        "conversationFiles": [
            {
                "fileId": row["id"],
                "threadId": row["thread_id"],
                "messageId": row["message_id"],
                "botId": row["bot_id"],
                "botName": row["bot_name"],
                "fileName": row["name"],
                "sizeBytes": row["size"],
                "sharedAt": row["created_at"],
                "inMainConversation": row["in_main_conversation"],
            }
            for row in rows
            if row["id"] is not None
        ],
        "conversationFileTotal": rows[0]["total"],
    }


async def first(db: Any, words: str, filters: tuple[object, ...], wait: float) -> dict[str, object]:
    return await _files(db, words, filters, 0, _FIRST, wait)


async def more(
    db: Any, words: str, filters: tuple[object, ...], skip: int, wait: float
) -> dict[str, object]:
    return await _files(db, words, filters, skip, _MORE, wait)
