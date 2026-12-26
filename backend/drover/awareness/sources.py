"""A person's calendar or mailbox, looked at item by item.

``catalog/watched-sources.json`` describes each server this knows: which tool to call, with which
arguments, where the items are and which fields say that one changed. Nothing here knows a provider.
Of an item only its id, a hash of its version, its time and a short title are kept, never its text.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

import drover.catalog
from drover.awareness.events import Event
from drover.memory.service import flatten

type Kind = Literal["calendar", "mail"]
type Call = Callable[[dict[str, object]], Awaitable[Mapping[str, object]]]

TITLE_CHARACTERS: Final = 120
_MOST_KEPT: Final = 1_000
# Two lists this long with nothing in common are two accounts, not one that changed.
_ENOUGH_TO_TELL: Final = 3


class SourceReader(BaseModel):
    """How one server's tool is read. Paths name a field by its dots; a number picks from a list."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    kind: Kind
    publisher: str
    documentation: str
    host: str
    tool: str
    arguments: dict[str, str | int]
    cursorArgument: str
    nextCursor: str
    pages: int
    daysBack: int
    daysAhead: int
    """Days from the start of today. A list of what lies ahead can also say that something is gone; a
    list of the newest cannot, because older things fall off it."""

    items: str
    id: str
    version: tuple[str, ...]
    time: tuple[str, ...]
    title: str
    leftOut: dict[str, str]
    """An item with one of these values counts as not there."""

    ownWords: dict[str, str]
    """A list in the item that holds this value when the person wrote the newest part themselves."""


class _Catalog(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: int
    checkedOn: str
    readers: tuple[SourceReader, ...]


@lru_cache(maxsize=1)
def readers() -> tuple[SourceReader, ...]:
    path = Path(drover.catalog.__file__).with_name("watched-sources.json")
    return _Catalog.model_validate_json(path.read_bytes()).readers


def reader_of(url: str, tool: str) -> SourceReader | None:
    """The reader for this tool of the server at this address."""
    host = urlsplit(url).hostname
    return next((known for known in readers() if (known.host, known.tool) == (host, tool)), None)


def kind_of_server(url: str) -> Kind | None:
    """What the server at this address keeps, when there is a reader for one of its tools."""
    host = urlsplit(url).hostname
    return next((known.kind for known in readers() if known.host == host), None)


@dataclass(frozen=True, slots=True)
class Window:
    """The days a read covers, from midnight to midnight where the person is."""

    start: datetime
    end: datetime
    zone: ZoneInfo

    @classmethod
    def of(cls, reader: SourceReader, zone: ZoneInfo, now: datetime) -> Window:
        today = now.astimezone(zone).date()
        return cls(
            datetime.combine(today - timedelta(days=reader.daysBack), time.min, zone),
            datetime.combine(today + timedelta(days=max(reader.daysAhead, 1)), time.min, zone),
            zone,
        )


@dataclass(frozen=True, slots=True)
class Item:
    version: str
    time: datetime | None
    title: str
    own: bool = False
    """Whether the person wrote the newest part. Known only for an item just read."""


@dataclass(frozen=True, slots=True)
class Reading:
    items: dict[str, Item]
    window: Window
    complete: bool
    """False when there was more than was read, or an item could not be understood."""


async def read(reader: SourceReader, call: Call, window: Window) -> Reading | None:
    """What the source lists now, or None when any page could not be read."""
    arguments: dict[str, object] = {
        name: value.format(
            start=f"{window.start:%Y-%m-%dT%H:%M:%S}",
            end=f"{window.end:%Y-%m-%dT%H:%M:%S}",
            zone=window.zone.key,
        )
        if isinstance(value, str)
        else value
        for name, value in reader.arguments.items()
    }
    items: dict[str, Item] = {}
    complete = True
    for _ in range(reader.pages):
        answer = _answer(await call(arguments))
        if answer is None:
            return None
        listed = answer.get(reader.items)
        if not isinstance(listed, list):
            # An empty list may be left out of the answer. That alone never says something is gone.
            listed, complete = [], False
        for entry in listed:
            if any(_field(entry, path) == value for path, value in reader.leftOut.items()):
                continue
            key, item = _field(entry, reader.id), _item(reader, entry, window.zone)
            if not isinstance(key, str) or not key or item is None:
                complete = False
            elif key not in items or item.version < items[key].version:
                items[key] = item
        cursor = answer.get(reader.nextCursor)
        if not isinstance(cursor, str) or not cursor:
            break
        arguments = arguments | {reader.cursorArgument: cursor}
    else:
        complete = False
    return Reading(items, window, complete)


def _answer(result: Mapping[str, object]) -> dict[str, object] | None:
    if result.get("isError") is True:
        return None
    found = result.get("structuredContent")
    if found is None:
        blocks = result.get("content")
        text = "".join(
            str(block.get("text", ""))
            for block in (blocks if isinstance(blocks, list) else [])
            if isinstance(block, dict) and block.get("type") == "text"
        )
        try:
            found = json.loads(text)
        except ValueError:
            return None
    return found if isinstance(found, dict) else None


def _field(value: object, path: str) -> object:
    for name in path.split("."):
        if isinstance(value, dict):
            value = value.get(name)
        elif isinstance(value, list) and value and name.lstrip("-").isdigit():
            value = value[int(name)] if -len(value) <= int(name) < len(value) else None
        else:
            return None
    return value


def _moment(value: object, zone: ZoneInfo) -> datetime | None:
    try:
        found = datetime.fromisoformat(value) if isinstance(value, str) else None
        if found is None:
            return None
        return (found if found.tzinfo else found.replace(tzinfo=zone)).astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _item(reader: SourceReader, entry: object, zone: ZoneInfo) -> Item | None:
    told = [_field(entry, path) for path in reader.version]
    if all(value is None for value in told):
        return None
    # One moment can be written in the time zone of whoever looks at it.
    same = [
        moment.isoformat()
        if isinstance(value, str) and "T" in value and (moment := _moment(value, zone))
        else value
        for value in told
    ]
    title = _field(entry, reader.title)
    return Item(
        hashlib.sha256(json.dumps(same, sort_keys=True).encode()).hexdigest()[:24],
        next((at for path in reader.time if (at := _moment(_field(entry, path), zone))), None),
        flatten(title)[:TITLE_CHARACTERS] if isinstance(title, str) else "",
        any(
            isinstance(held := _field(entry, path), list) and value in held
            for path, value in reader.ownWords.items()
        ),
    )


@dataclass(frozen=True, slots=True)
class Seen:
    """What the last read of one tool left to compare with."""

    account: str | None
    since: datetime | None
    until: datetime | None
    """The read did not reach what lies before ``since`` or from ``until`` on, so an item there that
    shows up later was only out of view."""

    items: dict[str, Item]

    @classmethod
    def load(cls, stored: object) -> Seen | None:
        if not isinstance(stored, dict):
            return None
        return cls(
            stored["account"],
            _stored(stored["since"]),
            _stored(stored["until"]),
            {
                key: Item(value[0], _stored(value[1]), value[2])
                for key, value in stored["items"].items()
            },
        )

    def dump(self) -> dict[str, object]:
        return {
            "account": self.account,
            "since": self.since and self.since.isoformat(),
            "until": self.until and self.until.isoformat(),
            "items": {
                key: [item.version, item.time and item.time.isoformat(), item.title]
                for key, item in self.items.items()
            },
        }


def _stored(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def compare(
    reader: SourceReader,
    tool: UUID,
    account: str | None,
    before: Seen | None,
    reading: Reading,
    now: datetime,
) -> tuple[list[Event], Seen]:
    """One event for each item that is new, changed or gone, and what to compare with next time.
    The first read of an account has nothing to compare with, so it says nothing."""
    ahead, items = reader.daysAhead > 0, reading.items
    times = [item.time for item in items.values() if item.time]
    since = min(times, default=None) if not ahead and not reading.complete else None
    until = reading.window.end if ahead else None
    if ahead and not reading.complete:
        until = max(times, default=until)
    if before is None or before.account != account or _another_account(before.items, items):
        return [], Seen(account, since, until, items)

    happened: list[Event] = []

    def note(what: str, key: str, item: Item, summary: str) -> None:
        identity = f"{tool} {what} {key} {item.version} {now.isoformat()}"
        happened.append(
            Event(
                source=reader.kind,
                kind=f"{reader.kind}_{'sent' if item.own else what}",
                key=hashlib.sha256(identity.encode()).hexdigest(),
                occurred_at=now if ahead or item.time is None else min(item.time, now),
                reference=f"{reader.kind}:{key}"[:500],
                summary=summary,
            )
        )

    for key, item in items.items():
        old = before.items.get(key)
        if old is None:
            hidden = item.time is not None and (
                (before.since is not None and item.time < before.since)
                or (before.until is not None and item.time >= before.until)
            )
            if not hidden:
                note("new", key, item, _summary(item, ahead))
        elif old.version != item.version:
            moved = ahead and old.time != item.time and old.time and item.time
            note(
                "changed",
                key,
                item,
                f"{item.title}, was at {_at(old.time)}, now at {_at(item.time)}"
                if moved and old.time and item.time
                else _summary(item, ahead),
            )
    missing = {key: item for key, item in before.items.items() if key not in items}
    if reading.complete:
        for key, item in missing.items():
            if ahead and item.time and now < item.time < reading.window.end:
                note("gone", key, item, _summary(item, ahead))
        kept = items
    else:
        start = reading.window.start
        kept = {key: old for key, old in missing.items() if old.time and old.time >= start} | items
    return happened, Seen(account, since, until, _newest(kept))


def _another_account(before: dict[str, Item], items: dict[str, Item]) -> bool:
    return min(len(before), len(items)) >= _ENOUGH_TO_TELL and before.keys().isdisjoint(items)


def _newest(items: dict[str, Item]) -> dict[str, Item]:
    if len(items) <= _MOST_KEPT:
        return items
    oldest = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(items.items(), key=lambda pair: pair[1].time or oldest, reverse=True)
    return dict(ordered[:_MOST_KEPT])


def _at(moment: datetime) -> str:
    return f"{moment:%Y-%m-%dT%H:%MZ}"


def _summary(item: Item, ahead: bool) -> str:
    return f"{item.title}, at {_at(item.time)}" if ahead and item.time else item.title
