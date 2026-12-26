"""The changes a dream proposes to a person's notes and plan with one bot, and how they are made and
taken back. An entry is only ever taken away while it is as the dream saw it, so an edit made since
stays. Every change keeps what it took away."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

import asyncpg

from drover.awareness import items
from drover.memory.contracts import MemoryNoteOrigin
from drover.memory.service import (
    _NOTE_LOCK_SEED,
    Access,
    DbConnection,
    MemoryPlans,
    _removed,
    _text_length,
    removed_from_json,
    removed_to_json,
)

type Stored = dict[str, Any]
type Place = Literal["notes", "plan"]
type Kind = Literal["merged", "reworded", "retired", "added"]
type State = Literal["waiting", "applied", "left", "undone", "kept"]

LISTS = ("goals", "upcoming", "loops", "ideas")

# What a person sees in their conversations with this bot (review_excerpt has the same rule): their
# own words and the bot's replies, and nothing a routine wrote. ``m`` is the message, ``t`` its
# conversation and $2 the person.
SPOKEN = """t.audience_user_id=$2 AND t.owner_user_id=$2
    AND t.origin NOT IN ('initiative','delegation')
    AND m.position IS NOT NULL AND m.deleted_at IS NULL AND m.shelved_at IS NULL AND NOT m.withheld
    AND m.schedule_id IS NULL AND (m.role='assistant' OR m.role='user' AND m.author_user_id=$2)"""


@dataclass(slots=True)
class Change:
    """One change. A note is stored as its row and a plan entry as its stored value, each with the
    list it is in. ``at`` holds the places in the plan the entries were taken from."""

    place: Place
    kind: Kind
    before: list[Stored]
    after: Stored | None
    message: str | None = None
    at: list[int] = field(default_factory=list)
    state: State = "waiting"

    @property
    def list_name(self) -> str | None:
        return (self.after or self.before[0])["list"] if self.place == "plan" else None

    @property
    def grows(self) -> int:
        """How many characters this change adds to its place, or less than 0 when it frees some."""
        after = _text_length(text_of(self.after)) if self.after else 0
        return after - sum(_text_length(text_of(entry)) for entry in self.before)


def text_of(stored: Stored) -> str:
    entry = stored.get("entry", stored)
    text = entry.get("text")
    return text if isinstance(text, str) else ""


def changes_from_json(raw: str) -> list[Change]:
    return [Change(**value) for value in json.loads(raw)]


def changes_to_json(changes: Sequence[Change]) -> str:
    return json.dumps([asdict(change) for change in changes], separators=(",", ":"))


@dataclass(slots=True)
class Held:
    """What is stored now: the notes by id, the plan and when it last changed, and of the messages
    asked for the ones the person still sees."""

    notes: dict[str, Stored]
    plan: dict[str, Any]
    plan_at: datetime | None
    messages: dict[str, MemoryNoteOrigin] = field(default_factory=dict)
    # The messages something in the plan was already made of, also when it is closed by now.
    used_up: frozenset[str] = frozenset()

    def entries(self, name: str) -> list[Stored]:
        return cast("list[Stored]", self.plan.setdefault(name, []))

    def used(self, place: Place) -> int:
        if place == "plan":
            return MemoryPlans._plan_used(self.plan)
        return sum(_text_length(note["text"]) for note in self.notes.values())

    def copy(self) -> Held:
        plan = cast("dict[str, Any]", json.loads(json.dumps(self.plan)))
        return Held(dict(self.notes), plan, self.plan_at, self.messages, self.used_up)


def note_value(row: asyncpg.Record) -> Stored:
    return cast("Stored", json.loads(removed_to_json(_removed(row))))


async def hold(db: DbConnection, bot: UUID, user: UUID) -> None:
    """Keeps every other change to these notes and this plan out until the transaction ends."""
    await MemoryPlans._lock(db, bot, user, _NOTE_LOCK_SEED)
    await items.lock_plan(db, user)


async def read_held(
    db: DbConnection, bot: UUID, user: UUID, changes: Sequence[Change] = ()
) -> Held:
    notes = await MemoryPlans._notes(db, bot, user)
    plan, plan_at = await items.read_plan(db, user)
    cited = [UUID(change.message) for change in changes if change.message]
    messages = (
        await db.fetch(
            f"""SELECT m.id,m.thread_id,t.is_main,EXISTS(SELECT FROM awareness_items i
                  WHERE i.audience_user_id=$2
                  AND i.evidence @> jsonb_build_array(jsonb_build_object('ref',m.id::text))) AS used
                FROM messages m JOIN threads t ON t.id=m.thread_id
                WHERE m.id=ANY($3::uuid[]) AND t.bot_id=$1 AND {SPOKEN}""",  # noqa: S608 - fixed text.
            bot,
            user,
            cited,
        )
        if cited
        else []
    )
    return Held(
        {str(row["id"]): note_value(row) for row in notes},
        {name: [] for name in LISTS} | (plan or {}),
        plan_at,
        {
            str(row["id"]): MemoryNoteOrigin(
                threadId=row["thread_id"], messageId=row["id"], isMain=row["is_main"]
            )
            for row in messages
        },
        frozenset(str(row["id"]) for row in messages if row["used"]),
    )


def _find(held: Held, stored: Stored) -> int | None:
    """Where the entry is as the dream saw it. A dream kept before the plan was the person's own does
    not name the bot that wrote an entry, and the same moment may be written in another way."""
    wanted = _facts(stored["entry"])
    for place, entry in enumerate(held.entries(stored["list"])):
        facts = _facts(entry)
        if wanted["bot_id"] is None:
            facts["bot_id"] = None
        if facts == wanted:
            return place
    return None


def _facts(entry: Stored) -> Stored:
    facts = {
        "bot_id": None,
        "tainted": False,
        **{key: entry.get(key) for key in ("id", "text", "source", "source_ref")},
        **{key: entry[key] for key in ("bot_id", "tainted") if entry.get(key)},
    }
    for key in ("due", "updated_at"):
        value = entry.get(key)
        facts[key] = datetime.fromisoformat(value) if isinstance(value, str) else None
    return facts


def _same_note(held: Held, note: Stored) -> bool:
    """Every edit moves the time. The conversation a note came from may be gone meanwhile."""
    now = held.notes.get(note["id"])
    return now is not None and all(now[key] == note[key] for key in ("text", "updated_at"))


def _make_notes(held: Held, change: Change, now: datetime) -> bool:
    if not all(_same_note(held, note) for note in change.before):
        return False
    change.before = [held.notes.pop(note["id"]) for note in change.before]
    if change.after:
        change.after["updated_at"] = str(now)
        held.notes[change.after["id"]] = change.after
    return True


def _make_plan(held: Held, change: Change, now: datetime) -> bool:
    if any(_find(held, entry) is None for entry in change.before):
        return False
    after = change.after
    if change.kind == "added" and after is not None:
        said = {text_of(entry) for name in LISTS for entry in held.entries(name)}
        if (
            change.message not in held.messages
            or change.message in held.used_up
            or text_of(after) in said
        ):
            return False
    change.at = []
    for entry in change.before:
        place = cast("int", _find(held, entry))
        # What is taken away is kept as it stood, so an undo puts back exactly that.
        entry["entry"] = held.entries(entry["list"]).pop(place)
        change.at.append(place)
    if after is not None:
        after["entry"]["updated_at"] = now.isoformat()
        entries = held.entries(after["list"])
        entries.insert(change.at[0] if change.at else len(entries), after["entry"])
    return True


def _take_back_notes(held: Held, change: Change) -> bool:
    if change.after:
        if not _same_note(held, change.after):
            return False
        held.notes.pop(change.after["id"])
    held.notes.update({note["id"]: note for note in change.before})
    return True


def _take_back_plan(held: Held, change: Change) -> bool:
    if change.after:
        place = _find(held, change.after)
        if place is None:
            return False
        held.entries(change.after["list"]).pop(place)
    for entry, place in zip(reversed(change.before), reversed(change.at), strict=True):
        held.entries(entry["list"]).insert(place, entry["entry"])
    return True


def make(held: Held, changes: Sequence[Change], now: datetime) -> None:
    """Makes in ``held`` each change whose entries are still as the dream saw them."""
    for change in changes:
        made = (_make_notes if change.place == "notes" else _make_plan)(held, change, now)
        change.state = "applied" if made else "left"


def take_back(held: Held, changes: Sequence[Change]) -> None:
    """The other way round, last change first, where what the dream wrote is still as it wrote it."""
    for change in reversed(changes):
        if change.state == "applied":
            undo = _take_back_notes if change.place == "notes" else _take_back_plan
            change.state = "undone" if undo(held, change) else "kept"


async def save(
    db: DbConnection, access: Access, bot: UUID, before: Held, after: Held, plan_at: datetime | None
) -> None:
    """Writes what differs. ``plan_at`` is when the plan now counts as changed, and None when it
    did not exist before the dream."""
    gone = [UUID(key) for key, note in before.notes.items() if after.notes.get(key) != note]
    new = [
        removed_from_json(json.dumps(note).encode())
        for key, note in after.notes.items()
        if before.notes.get(key) != note
    ]
    if gone:
        await db.execute("DELETE FROM memories WHERE id=ANY($1::uuid[])", gone)
    if new:
        # A conversation deleted meanwhile leaves its notes without a source, as its deletion does.
        sources = [note.source_thread_id for note in new if note.source_thread_id]
        there = {
            row["id"]
            for row in await db.fetch("SELECT id FROM threads WHERE id=ANY($1::uuid[])", sources)
        }
        await db.executemany(
            """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,written_by_bot_id,
                 written_by_user_id,source_thread_id,source_message_id,tainted,created_at,updated_at)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
            [
                (
                    note.id,
                    access.space_id,
                    access.user_id,
                    bot,
                    note.text,
                    note.written_by_bot_id,
                    note.written_by_user_id,
                    note.source_thread_id if note.source_thread_id in there else None,
                    note.source_message_id if note.source_thread_id in there else None,
                    note.tainted,
                    note.created_at,
                    note.updated_at,
                )
                for note in new
            ],
        )
    if after.plan == before.plan:
        return
    await items.save_plan(
        db, access.space_id, access.user_id, before.plan, after.plan, plan_at or datetime.now(UTC)
    )
    if plan_at is None:
        await db.execute("DELETE FROM person_plans WHERE audience_user_id=$1", access.user_id)
