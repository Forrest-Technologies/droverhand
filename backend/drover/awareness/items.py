"""The open matters of one person, one row each, and the plan they are part of.

A person's plan has four lists. Goals and ideas are text in ``person_plans``. What is coming up and
what is still open are rows of ``awareness_items``, so each can carry its evidence, who owes it and
when to look again. Everything that reads or writes the plan sees the four lists as before.
"""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

import asyncpg

type Connection = asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any]
type Kind = Literal["promise", "expectation", "observation", "watch"]
type Plan = dict[str, Any]
type Closed = Literal["done", "dismissed"]

LISTS: Final = ("goals", "upcoming", "loops", "ideas")
_ROWS: Final = ("upcoming", "loops")
# Which list a kind is shown in, and the kind an entry written into a list becomes.
_LIST_OF: Final = "CASE WHEN {0}.kind IN ('promise','expectation') THEN 'loops' ELSE 'upcoming' END"
_KIND_OF: Final = """CASE WHEN n.list<>'loops' THEN
    CASE WHEN n.kind='watch' THEN 'watch' ELSE 'observation' END
  WHEN n.owed_by IS NULL THEN 'promise' ELSE 'expectation' END"""
_MOMENT: Final = "(to_jsonb({0} AT TIME ZONE 'UTC')#>>'{{}}')||'+00:00'"

# Every change to a person's plan or items holds this lock, so each one starts from the last.
_LOCK: Final = (
    "SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text||$1::uuid::text,$2))"
)
_LOCK_SEED: Final = 0x44524F564552544E


def can_be_due(moment: datetime) -> bool:
    """Whether this is a date somebody meant. A model may send the year 1 for "no date", and at
    either end of the calendar a moment cannot be told in every time zone."""
    return 1970 <= moment.year < 9999


def plan_sql(person: str, *, noticed_by: bool = False) -> str:
    """The person's whole plan as one jsonb value, for a query where ``person`` is the parameter that
    names them. NULL when they never had a plan. ``noticed_by`` adds the name of the bot that added
    an entry."""
    name = (
        ",'noticed_by',(SELECT b.name FROM bots b WHERE b.id=i.noticed_by_bot_id)"
        if noticed_by
        else ""
    )
    return f"""(SELECT p.content||'{{"upcoming":[],"loops":[]}}'::jsonb||coalesce((
        SELECT jsonb_object_agg(shown.list,shown.entries) FROM (
          SELECT {_LIST_OF.format("i")} AS list,jsonb_agg(jsonb_build_object(
              'id',i.id,'text',i.title,'due',{_MOMENT.format("i.due_at")},
              'source',i.evidence->0->>'source','source_ref',i.evidence->0->>'ref',
              'evidence',i.evidence,'owed_by',i.owed_by,'tainted',i.tainted,'updated_at',{_MOMENT.format("i.updated_at")},
              'bot_id',i.noticed_by_bot_id,'kind',i.kind{name}) ORDER BY i.updated_at,i.id) AS entries
          FROM awareness_items i
          WHERE i.audience_user_id={person} AND i.state IN ('open','waiting') GROUP BY 1) shown
        ),'{{}}'::jsonb) FROM person_plans p WHERE p.audience_user_id={person})"""  # noqa: S608 - fixed text.


_READ = f"""SELECT {plan_sql("$1")}::text AS content,
    (SELECT updated_at FROM person_plans WHERE audience_user_id=$1) AS updated_at"""  # noqa: S608 - fixed text.

# Something that is owed to the person is looked at when it is due, unless the lead asked for an
# earlier look. checks.py does the looking.
_LOOKS_AT_DUE: Final = """(excluded.next_check_at IS DISTINCT FROM i.due_at OR i.kind<>'expectation'
  OR i.state NOT IN ('open','waiting')) AND (i.check_reason IS NULL OR i.next_check_at IS NULL
  OR excluded.next_check_at<=i.next_check_at)"""

# A matter that is closed stays for a while with what showed it, so the same source cannot open it
# again. What the person removed keeps no words, only the names of its sources.
_SAVE = f"""WITH gone AS (
  UPDATE awareness_items SET state=$7::text,updated_at=$4,title=CASE WHEN $7::text='dismissed' THEN '' ELSE title END,
    owed_by=CASE WHEN $7::text='dismissed' THEN NULL ELSE owed_by END,
    evidence=CASE WHEN $7::text='dismissed' THEN (
      SELECT coalesce(jsonb_agg(e.value-'title'),'[]'::jsonb) FROM jsonb_array_elements(evidence) e)
      ELSE evidence END
   WHERE audience_user_id=$2 AND id=ANY($5::uuid[])),
written AS (
  INSERT INTO awareness_items AS i (id,space_id,audience_user_id,kind,title,owed_by,due_at,evidence,
    noticed_by_bot_id,tainted,created_at,updated_at,changed_at,next_check_at)
  SELECT n.id,$1,$2,{_KIND_OF},n.text,n.owed_by,n.due,
    coalesce(n.evidence,jsonb_build_array(jsonb_build_object('source',n.source,'ref',n.source_ref))),
    n.bot_id,coalesce(n.tainted,false),$4,n.updated_at,$4,
    CASE WHEN n.list='loops' AND n.owed_by IS NOT NULL THEN n.due END
  FROM jsonb_to_recordset($6::jsonb) AS n(id uuid,list text,text text,due timestamptz,source text,
    source_ref text,evidence jsonb,owed_by text,tainted boolean,bot_id uuid,updated_at timestamptz,
    kind text)
  ON CONFLICT (space_id,id) DO UPDATE SET
    kind=CASE WHEN i.kind='watch' AND excluded.kind='observation' THEN i.kind ELSE excluded.kind END,
    title=excluded.title,owed_by=excluded.owed_by,due_at=excluded.due_at,state='open',
    evidence=excluded.evidence,
    changed_at=CASE WHEN i.due_at IS DISTINCT FROM excluded.due_at OR i.evidence<>excluded.evidence
      THEN excluded.changed_at ELSE i.changed_at END,
    next_check_at=CASE WHEN {_LOOKS_AT_DUE} THEN excluded.next_check_at ELSE i.next_check_at END,
    check_reason=CASE WHEN {_LOOKS_AT_DUE} THEN NULL ELSE i.check_reason END,
    noticed_by_bot_id=excluded.noticed_by_bot_id,tainted=excluded.tainted,
    updated_at=excluded.updated_at)
INSERT INTO person_plans (space_id,audience_user_id,content,updated_at) VALUES ($1,$2,$3::jsonb,$4)
ON CONFLICT (space_id,audience_user_id)
DO UPDATE SET content=excluded.content,updated_at=excluded.updated_at"""  # noqa: S608 - fixed text.


async def lock_plan(db: Connection, user: UUID) -> None:
    """One plan for each person and space, whichever of their bots writes to it."""
    await db.execute(_LOCK, user, _LOCK_SEED)


async def read_plan(db: Connection, user: UUID) -> tuple[Plan | None, datetime | None]:
    """The person's plan and when it last changed."""
    row = await db.fetchrow(_READ, user)
    if row is None or row["content"] is None:
        return None, None
    return json.loads(row["content"]), row["updated_at"]


async def save_plan(
    db: Connection,
    space: UUID,
    user: UUID,
    before: Plan | None,
    after: Plan,
    at: datetime,
    *,
    closed: Closed = "done",
) -> None:
    """Writes what differs between two readings of the plan. What is no longer in it is ``closed``.
    The caller holds the lock."""
    old, new = _entries(before or {}), _entries(after)
    await db.execute(
        _SAVE,
        space,
        user,
        json.dumps({name: after.get(name, []) for name in LISTS if name not in _ROWS}),
        at,
        [UUID(key) for key in old.keys() - new.keys()],
        json.dumps([entry for key, entry in new.items() if old.get(key) != entry]),
        closed,
    )


async def made_of(db: Connection, user: UUID, ref: str) -> list[asyncpg.Record]:
    """Every matter this source is evidence of, open or not, the open ones first. A pattern only
    counts it as an example."""
    return await db.fetch(
        """SELECT id,state,evidence::text AS evidence FROM awareness_items
           WHERE audience_user_id=$1 AND kind<>'watch'
             AND evidence @> jsonb_build_array(jsonb_build_object('ref',$2::text))
           ORDER BY state IN ('open','waiting') DESC,updated_at DESC""",
        user,
        ref,
    )


def _entries(plan: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(entry["id"]): {**entry, "list": name} for name in _ROWS for entry in plan.get(name, [])
    }


async def add_evidence(
    db: Connection,
    user: UUID,
    item: UUID,
    evidence: list[dict[str, Any]],
    changed: datetime | None = None,
) -> None:
    """Keeps this as what shows the matter. ``changed`` makes it news, so it may be raised again."""
    await db.execute(
        """UPDATE awareness_items SET evidence=$3::jsonb,changed_at=coalesce($4,changed_at)
           WHERE audience_user_id=$1 AND id=$2""",
        user,
        item,
        json.dumps(evidence),
        changed,
    )


async def forget_bot(db: Connection, space: UUID, user: UUID, bot: UUID, at: datetime) -> None:
    """Removes what one bot added for this person: matters, plan entries, events and log lines."""
    await lock_plan(db, user)
    plan, _ = await read_plan(db, user)
    if plan is not None:
        kept = {
            name: [entry for entry in plan[name] if entry.get("bot_id") != str(bot)]
            for name in LISTS
            if name in plan
        }
        if kept != {name: plan[name] for name in kept}:
            await save_plan(db, space, user, plan, kept, at)
    await db.execute(
        """WITH events AS (DELETE FROM awareness_events WHERE audience_user_id=$1 AND bot_id=$2),
           log AS (DELETE FROM awareness_log WHERE audience_user_id=$1 AND bot_id=$2)
           DELETE FROM awareness_items WHERE audience_user_id=$1 AND noticed_by_bot_id=$2""",
        user,
        bot,
    )
