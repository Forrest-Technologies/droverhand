"""When an open matter is looked at again: once at its due time when somebody owes it to the person,
and whenever the lead asked for a look.

Code answers first and calls no model for it. A matter that was settled needs no look, one whose
source has news that no pass has read yet is judged by the pass that reads it, and one whose source
cannot be read waits. What is left starts a planning pass, within the limits.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from drover.awareness import log
from drover.awareness.events import Event, record_event
from drover.awareness.evidence import CONVERSATION, NOTE
from drover.awareness.items import Connection
from drover.awareness.sources import reader_of
from drover.policy import Policy

SOURCE: Final = "checks"
NOT_SEEN: Final = "expected_not_seen"
ASKED: Final = "look_again"
# After this many looks that changed nothing, a matter is left to the nightly dream.
MOST_UNCHANGED: Final = 3
_MOST_AT_ONCE: Final = 50
_OPEN: Final = ("open", "waiting")

_DUE: Final = """
SELECT i.id,i.kind,i.title,i.state,i.due_at,i.next_check_at,i.check_reason,i.tainted,
  coalesce(i.raised_at>=i.changed_at,false) AS told,
  ARRAY(SELECT DISTINCT s.value->>'source' FROM jsonb_array_elements(i.evidence) s) AS sources,
  EXISTS(SELECT FROM awareness_events e JOIN jsonb_array_elements(i.evidence) s
      ON s.value->>'ref'=e.reference
     WHERE e.audience_user_id=$1 AND e.handled_at IS NULL
       AND NOT (e.kind='mail_sent' AND i.kind='expectation')
       AND coalesce(e.occurred_at>(s.value->>'at')::timestamptz,true)) AS arrived,
  (SELECT count(*) FROM awareness_log l WHERE l.audience_user_id=$1 AND l.item_id=i.id
     AND l.reason='looked' AND l.created_at>=i.changed_at) AS looks,
  (SELECT count(*) FROM awareness_log l WHERE l.audience_user_id=$1
     AND l.reason='looked' AND l.created_at>=$3) AS today
 FROM awareness_items i WHERE i.audience_user_id=$1 AND i.next_check_at<=$2
 ORDER BY i.next_check_at,i.id LIMIT $4 FOR UPDATE OF i SKIP LOCKED"""


@dataclass(frozen=True, slots=True)
class Reach:
    """Which of the person's sources the change check looks at, and which it could not read now."""

    watched: frozenset[str]
    unread: frozenset[str]


@dataclass(frozen=True, slots=True)
class Found:
    """What a pass starts for."""

    not_seen: bool = False
    asked: bool = False


def needed(sources: Collection[str], watched: Collection[str]) -> frozenset[str]:
    """The sources to read before somebody is told that a thing did not arrive: where it was said,
    or the mailbox when it was only said in a chat."""
    named = frozenset(sources) - {CONVERSATION, NOTE}
    return named or frozenset({"mail"}) & frozenset(watched)


def gap(policy: Policy) -> timedelta:
    return timedelta(minutes=policy.limit("LookAgainGapMinutes"))


async def take(
    db: Connection,
    policy: Policy,
    space: UUID,
    user: UUID,
    bot: UUID,
    zone: ZoneInfo,
    reach: Reach,
    now: datetime,
) -> Found:
    """Settles every look that is due, in the transaction that starts the pass for those that need
    one. A look that needs one becomes an event, which the pass is given."""
    today = now.astimezone(zone).date()
    rows = await db.fetch(
        _DUE, user, now, datetime.combine(today, time.min, zone).astimezone(UTC), _MOST_AT_ONCE
    )
    left = policy.limit("MaxLooksPerDay") - (rows[0]["today"] if rows else 0)
    tomorrow = datetime.combine(today + timedelta(days=1), time.min, zone).astimezone(UTC)
    found: set[str] = set()
    for row in rows:
        reason, again = _answer(row, reach, left, now + gap(policy), tomorrow)
        # A look before the due time does not take the place of the one at it.
        at_due = reason == "looked" and _waits_for(row, now)
        await db.execute(
            """UPDATE awareness_items SET next_check_at=$3,
                 check_reason=CASE WHEN NOT $4 THEN check_reason END WHERE audience_user_id=$1 AND id=$2""",
            user,
            row["id"],
            row["due_at"] if at_due else again,
            at_due,
        )
        await log.note(db, space, user, reason, now, item=row["id"], bot=bot)
        if reason != "looked":
            continue
        left -= 1
        kind = NOT_SEEN if row["kind"] == "expectation" and _is_over(row, now) else ASKED
        found.add(kind)
        why = f": {row['check_reason']}" if row["check_reason"] else ""
        await record_event(
            db,
            space,
            user,
            Event(
                source=SOURCE,
                kind=kind,
                key=f"{row['id']} {row['next_check_at'].isoformat()}",
                occurred_at=now,
                reference=str(row["id"]),
                summary=f"{row['title']}{why}",
                tainted=row["tainted"],
            ),
        )
    return Found(NOT_SEEN in found, ASKED in found)


def _answer(
    row: Mapping[str, Any], reach: Reach, left: int, later: datetime, tomorrow: datetime
) -> tuple[log.Reason, datetime | None]:
    """What becomes of one look, and when the matter is looked at after that."""
    if row["state"] not in _OPEN:
        return ("dismissed" if row["state"] == "dismissed" else "closed"), None
    if row["check_reason"] is None and row["told"]:
        return "already_raised", None
    if row["arrived"]:
        return "news_first", later
    if needed(row["sources"], reach.watched) & reach.unread:
        return "unreadable", later
    if row["looks"] >= MOST_UNCHANGED:
        return "left_alone", None
    if left <= 0:
        return "enough_today", tomorrow
    return "looked", None


def _is_over(row: Mapping[str, Any], now: datetime) -> bool:
    return row["due_at"] is not None and row["due_at"] <= now


def _waits_for(row: Mapping[str, Any], now: datetime) -> bool:
    """Whether somebody still has time to do what they owe."""
    return row["kind"] == "expectation" and row["due_at"] is not None and row["due_at"] > now


async def look_later(db: Connection, user: UUID, item: UUID, at: datetime) -> None:
    """Looks once more, because this look came to nothing."""
    await db.execute(
        """UPDATE awareness_items SET next_check_at=$3
           WHERE audience_user_id=$1 AND id=$2 AND next_check_at IS NULL AND state=ANY($4::text[])""",
        user,
        item,
        at,
        list(_OPEN),
    )


async def pass_failed(db: Connection, user: UUID, run: UUID, at: datetime) -> None:
    """Nobody answered the looks this pass was started for, so each is due again."""
    for row in await db.fetch(
        "SELECT reference FROM awareness_events WHERE audience_user_id=$1 AND run_id=$2 AND source=$3",
        user,
        run,
        SOURCE,
    ):
        await look_later(db, user, UUID(row["reference"]), at)


async def sources_read(db: Connection, user: UUID, run: UUID) -> frozenset[str]:
    """What this pass, or a bot it asked, read without an error."""
    rows = await db.fetch(
        """SELECT DISTINCT c.tool_name,t.name,n.url FROM runs r
             JOIN tool_calls c ON c.space_id=r.space_id AND c.run_id=r.id
             JOIN tools t ON t.space_id=c.space_id AND t.id=c.tool_id AND t.sensitivity='read'
             JOIN tool_connections n ON n.space_id=t.space_id AND n.id=t.tool_connection_id
           WHERE r.root_run_id=$1 AND c.audience_user_id=$2 AND c.status='completed' AND NOT c.is_error""",
        run,
        user,
    )
    found: set[str] = set()
    for row in rows:
        reader = reader_of(row["url"], row["name"])
        # Other reads on the same server, such as listing labels, say nothing about arrivals.
        if reader is not None:
            found.add(reader.kind)
        elif row["tool_name"] not in {"mail", "calendar"}:
            found.add(row["tool_name"])
    return frozenset(found)


async def ask(
    db: Connection,
    policy: Policy,
    user: UUID,
    run: UUID,
    item: UUID,
    at: datetime,
    reason: str,
    now: datetime,
) -> tuple[datetime | None, str | None]:
    """The lead wants to look at this again. When that will be, or None and why not."""
    row = await db.fetchrow(
        """SELECT i.kind,i.due_at,i.changed_at,i.raised_at,
             (SELECT count(*) FROM awareness_log l WHERE l.audience_user_id=$1 AND l.item_id=i.id
               AND l.reason='looked' AND l.created_at>=i.changed_at) AS looks
           FROM awareness_items i
           WHERE i.audience_user_id=$1 AND i.id=$2 AND i.state=ANY($3::text[]) FOR UPDATE OF i""",
        user,
        item,
        list(_OPEN),
    )
    if row is None:
        return None, (
            f"There is no open entry with the id {item} in loops or upcoming. plan_read shows the plan."
        )
    if row["looks"] >= MOST_UNCHANGED:
        return None, (
            f"You looked at this {MOST_UNCHANGED} times and nothing changed. Leave it until something does."
        )
    when: datetime = max(at, now + gap(policy))
    on_its_own = _waits_for(row, now) and row["due_at"] <= when
    if on_its_own:
        when = row["due_at"]
    await db.execute(
        """UPDATE awareness_items SET next_check_at=$3,check_reason=$4,
             tainted=tainted OR (SELECT r.tainted FROM runs r WHERE r.id=$5)
           WHERE audience_user_id=$1 AND id=$2""",
        user,
        item,
        when,
        None if on_its_own else reason,
        run,
    )
    return when, None
