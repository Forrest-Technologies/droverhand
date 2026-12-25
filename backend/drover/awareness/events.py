"""Something that happened, and what was decided about it. Both hold references and a short summary,
never a whole email or tool result, and both are kept for a limited time."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from drover.awareness.items import Connection
from drover.ids import uuid7

SUMMARY_CHARACTERS: Final = 300


@dataclass(frozen=True, slots=True)
class Event:
    source: str
    kind: str
    key: str
    """What makes a second report of the same thing the same event, within one source."""

    occurred_at: datetime
    reference: str | None = None
    summary: str = ""
    tainted: bool = True
    bot: UUID | None = None


async def record_event(db: Connection, space: UUID, user: UUID, event: Event) -> bool:
    """Notes the event in the caller's transaction. False when it was already noted."""
    return bool(
        await db.fetchval(
            """INSERT INTO awareness_events(id,space_id,audience_user_id,source,kind,reference,summary,
                 dedupe_key,occurred_at,tainted,bot_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
               ON CONFLICT(space_id,audience_user_id,source,dedupe_key) DO NOTHING RETURNING true""",
            uuid7(),
            space,
            user,
            event.source,
            event.kind,
            event.reference,
            event.summary[:SUMMARY_CHARACTERS],
            event.key,
            event.occurred_at,
            event.tainted,
            event.bot,
        )
    )
