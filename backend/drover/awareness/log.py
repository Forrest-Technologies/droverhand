"""Why something was said to a person or kept quiet, one line for each decision, as a fixed code."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from drover.awareness.items import Connection
from drover.ids import uuid7

type Reason = Literal[
    "raised",
    "raised_in_brief",
    "raised_with_draft",
    "already_raised",
    "closed",
    "dismissed",
    "muted",
    "kind_off",
    "no_evidence",
    "not_read",
    # What became of a look at an open matter (checks.py).
    "looked",
    "news_first",
    "unreadable",
    "left_alone",
    "enough_today",
]


async def note(
    db: Connection,
    space: UUID,
    user: UUID,
    reason: Reason,
    now: datetime,
    *,
    item: UUID | None = None,
    bot: UUID | None = None,
    run: UUID | None = None,
) -> None:
    await db.execute(
        """INSERT INTO awareness_log(id,space_id,audience_user_id,item_id,bot_id,run_id,reason,created_at)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",
        uuid7(),
        space,
        user,
        item,
        bot,
        run,
        reason,
        now,
    )
