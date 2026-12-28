"""What shows that a matter is open: a message the person can see in one of their private
conversations, or an item that a read tool returned.

A model names its evidence and code looks it up. What cannot be found is no evidence, so a planning
pass cannot add a matter nobody mentioned. The time of the evidence is also what "Friday" is counted
from, never the time a pass happens to run.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from drover.awareness.items import Connection, can_be_due
from drover.awareness.sources import kind_of_server

MESSAGE: Final = "message:"
CONVERSATION: Final = "conversation"
NOTE: Final = "note"
_TITLE_CHARACTERS: Final = 120
_REFERENCE_CHARACTERS: Final = 400
_SHORTEST_ID: Final = 4
_MOST_KEPT: Final = 30
# A day without a time: early enough that something can still be done about it that day.
_DAY_ENDS: Final = time(14)
_DAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY: Final = re.compile(rf"(today|tomorrow|{'|'.join(_DAYS)})(?:,? (?:at )?(\d{{1,2}}:\d{{2}}))?")


@dataclass(frozen=True, slots=True)
class Evidence:
    source: str
    ref: str
    at: datetime | None
    title: str = ""
    tainted: bool = True

    def stored(self) -> dict[str, object]:
        return {
            "source": self.source,
            "ref": self.ref,
            "at": self.at.isoformat() if self.at else None,
            "title": self.title,
        }

    def adds_to(self, known: Sequence[Mapping[str, Any]]) -> bool:
        """Whether this is news beside what is already kept: another source, or a later moment of one
        that goes on, such as the next reply in a mail thread."""
        return all(
            entry.get("ref") != self.ref
            or (
                self.at is not None
                and bool(entry.get("at"))
                and self.at > datetime.fromisoformat(entry["at"])
            )
            for entry in known
        )


def joined(known: Sequence[Mapping[str, Any]], found: Evidence) -> list[dict[str, Any]]:
    """The evidence with this added, the newest first and each source once with its latest moment."""
    others = [dict(entry) for entry in known if entry.get("ref") != found.ref]
    return [found.stored(), *others][:_MOST_KEPT]


VISIBLE_MESSAGES: Final = """
SELECT m.id,m.thread_id,m.created_at,m.tainted OR coalesce(r.tainted,false) AS tainted
  FROM messages m JOIN threads t ON t.space_id=m.space_id AND t.id=m.thread_id
  LEFT JOIN runs r ON r.id=m.run_id
 WHERE m.id=ANY($1::uuid[]) AND t.bot_id<>t.space_id AND t.audience_user_id=$2 AND t.owner_user_id=$2
   AND t.origin NOT IN ('initiative','delegation')
   AND m.position IS NOT NULL AND m.deleted_at IS NULL AND m.shelved_at IS NULL AND NOT m.withheld
   AND m.schedule_id IS NULL AND m.mark IS DISTINCT FROM 'initiative'
   AND (m.role='assistant' OR m.role='user' AND m.author_user_id=$2)
   AND NOT EXISTS(SELECT FROM person_initiative i WHERE i.audience_user_id=$2
     AND t.bot_id=ANY(i.private_bot_ids))"""

# What the change checks noted about one item of the person's calendar or mail.
_FROM_WATCHED: Final = """
SELECT source,reference,summary,occurred_at FROM awareness_events
 WHERE audience_user_id=$1 AND source IN ('calendar','mail') AND reference=ANY($2::text[])
 ORDER BY occurred_at DESC,id DESC LIMIT 1"""

# What the connected read tools answered in this run.
_FROM_ANSWERS: Final = """
SELECT c.tool_name,c.result::text AS result,n.url FROM tool_calls c
  JOIN tools t ON t.space_id=c.space_id AND t.id=c.tool_id AND t.sensitivity='read'
  JOIN tool_connections n ON n.space_id=t.space_id AND n.id=t.tool_connection_id
 WHERE c.run_id=$1 AND c.audience_user_id=$2 AND c.status='completed' AND NOT c.is_error
   AND strpos(c.result::text,$3)>0"""


async def find(db: Connection, user: UUID, run: UUID, named: object) -> Evidence | None:
    """The evidence a run names, or None when this person has no such message and no read tool
    returned such an item."""
    ref = named.strip()[:_REFERENCE_CHARACTERS] if isinstance(named, str) else ""
    try:
        message = UUID(ref.removeprefix(MESSAGE))
    except ValueError:
        message = None
    if message is not None:
        said = await db.fetchrow(VISIBLE_MESSAGES, [message], user)
        if said is not None:
            return Evidence(
                CONVERSATION, str(message), said["created_at"], tainted=bool(said["tainted"])
            )
    # An item the checks noted has a time of its own. The model may name it as the checks do or by
    # the id it saw in an answer.
    watched = await db.fetchrow(_FROM_WATCHED, user, [ref, f"mail:{ref}", f"calendar:{ref}"])
    if watched is not None:
        return Evidence(
            watched["source"],
            watched["reference"],
            watched["occurred_at"],
            watched["summary"][:_TITLE_CHARACTERS],
        )
    if len(ref) < _SHORTEST_ID:
        return None
    # The answer is stored as JSON, so the id is looked for as JSON writes it.
    written = json.dumps(ref, ensure_ascii=False)[1:-1]
    whole = re.compile(rf"(?<![\w-]){re.escape(written)}(?![\w-])")
    for row in await db.fetch(_FROM_ANSWERS, run, user, written):
        if whole.search(row["result"]):
            source = kind_of_server(row["url"]) or row["tool_name"]
            return Evidence(source, f"{source}:{ref}"[:_REFERENCE_CHARACTERS], None)
    return None


def due_at(value: str, said: datetime | None, zone: ZoneInfo) -> datetime | None:
    """When something is due, from an ISO date with or without a time, or from a day as somebody
    said it, counted from when they said it and where the person is. None for an empty value."""
    text = value.strip().lower()
    if not text:
        return None
    if found := _DAY.fullmatch(text):
        if said is None:
            raise ValueError("Nobody knows when that was said.")
        local = said.astimezone(zone)
        name, at = found.groups()
        ahead = (
            ("today", "tomorrow").index(name)
            if name in ("today", "tomorrow")
            # "Friday", said on a Friday, is the next one.
            else (_DAYS.index(name) - local.weekday() - 1) % 7 + 1
        )
        day = local.date() + timedelta(days=ahead)
        if at:
            return _moment(day, time.fromisoformat(at.zfill(5)), zone)
        ends = _moment(day, _DAY_ENDS, zone)
        # Said too late in the day for that.
        late = min(said + timedelta(hours=2), _moment(day, time(23, 59), zone))
        return ends if ends > said else late
    if "t" not in text and " " not in text:
        due = _moment(date.fromisoformat(text), _DAY_ENDS, zone)
    else:
        parsed = datetime.fromisoformat(value.strip())
        due = (parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)).astimezone(UTC)
    if not can_be_due(due):
        raise ValueError("Nobody means that date.")
    return due


def _moment(day: date, at: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, at, zone).astimezone(UTC)
