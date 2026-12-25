"""What each calendar and mail description reads, against the server's own recorded tool definition and
sample answers in its shape. Offline: no account is read."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from drover.awareness import sources
from drover.awareness.events import Event
from drover.awareness.sources import Reading, Seen, SourceReader, Window

FIXTURES = Path(__file__).parents[1] / "fixtures" / "adapters" / "watched-sources"
NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
ZONE = ZoneInfo("America/New_York")
TOOL = UUID(int=7)
_TYPES = {str: "string", int: "integer", bool: "boolean", list: "array", dict: "object"}


def _load(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text())
    return found


def _reader(kind: str) -> SourceReader:
    return next(reader for reader in sources.readers() if reader.kind == kind)


def _answer(kind: str) -> dict[str, Any]:
    found: dict[str, Any] = copy.deepcopy(_load(f"{kind}_answer")["answer"])
    return found


async def _read(
    kind: str,
    *answers: Mapping[str, object] | Exception,
    now: datetime = NOW,
    zone: ZoneInfo = ZONE,
) -> Reading | None:
    """One read that gets these answers, one a page."""
    waiting = list(answers)

    async def call(arguments: dict[str, object]) -> Mapping[str, object]:
        answer = waiting.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if "isError" in answer else {"structuredContent": answer}

    reader = _reader(kind)
    reading = await sources.read(reader, call, Window.of(reader, zone, now))
    assert not waiting or reading is None, "every page was asked for"
    return reading


async def _then(
    kind: str,
    before: Seen | None,
    *answers: Mapping[str, object],
    now: datetime = NOW,
    zone: ZoneInfo = ZONE,
) -> tuple[list[Event], Seen]:
    reading = await _read(kind, *answers, now=now, zone=zone)
    assert reading is not None
    events, seen = sources.compare(_reader(kind), TOOL, "account", before, reading, now)
    # What is kept goes through the database as JSON.
    loaded = Seen.load(json.loads(json.dumps(seen.dump())))
    assert loaded == seen
    return events, seen


def _told(events: list[Event]) -> list[tuple[str, str | None]]:
    return [(event.kind, event.reference) for event in events]


# --- the descriptions against the recorded definitions ------------------------------------------


def _follow(schema: dict[str, Any], defs: dict[str, Any], path: str) -> dict[str, Any]:
    for name in path.split("."):
        schema = defs[schema["$ref"].rsplit("/", 1)[1]] if "$ref" in schema else schema
        schema = schema["items"] if name.lstrip("-").isdigit() else schema["properties"][name]
    return defs[schema["$ref"].rsplit("/", 1)[1]] if "$ref" in schema else schema


def _check(value: object, schema: dict[str, Any], defs: dict[str, Any], at: str) -> None:
    schema = defs[schema["$ref"].rsplit("/", 1)[1]] if "$ref" in schema else schema
    assert schema["type"] == _TYPES[type(value)], at
    if isinstance(value, dict):
        for name, item in value.items():
            assert name in schema["properties"], f"{at}.{name} is not a field the server documents"
            _check(item, schema["properties"][name], defs, f"{at}.{name}")
    if isinstance(value, list):
        for item in value:
            _check(item, schema["items"], defs, at)


@pytest.mark.parametrize("reader", sources.readers(), ids=lambda reader: reader.kind)
async def test_a_description_names_only_what_the_server_offers(reader: SourceReader) -> None:
    recorded = _load(f"{reader.kind}_definition")
    assert recorded["provenance"] == "recorded" and reader.host in recorded["note"]
    tool = recorded["tool"]
    assert tool["name"] == reader.tool
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["annotations"]["destructiveHint"] is False
    sent: list[dict[str, object]] = []

    async def call(arguments: dict[str, object]) -> Mapping[str, object]:
        sent.append(arguments)
        more = {reader.nextCursor: "next"} if len(sent) < reader.pages else {}
        return {"structuredContent": {reader.items: [], **more}}

    await sources.read(reader, call, Window.of(reader, ZONE, NOW))
    offered = tool["inputSchema"]["properties"]
    for arguments in sent:
        _check(arguments, tool["inputSchema"], {}, "arguments")
    assert offered[reader.cursorArgument]["type"] == "string"
    given, defs = tool["outputSchema"], tool["outputSchema"]["$defs"]
    assert _follow(given, defs, reader.items)["type"] == "array"
    assert _follow(given, defs, reader.nextCursor)["type"] == "string"
    item = _follow(given, defs, reader.items)["items"]
    for path in (reader.id, reader.title, *reader.version, *reader.time, *reader.leftOut):
        assert _follow(item, defs, path)["type"] == "string", path
    _check(_answer(reader.kind), given, defs, "answer")


async def test_a_calendar_is_asked_for_today_and_the_next_seven_days_where_the_person_is() -> None:
    asked: list[dict[str, object]] = []

    async def call(arguments: dict[str, object]) -> Mapping[str, object]:
        asked.append(arguments)
        return {"content": [{"type": "text", "text": json.dumps(_answer("calendar"))}]}

    late = datetime(2026, 12, 29, 3, 0, tzinfo=UTC)  # still the 28th in New York
    reader = _reader("calendar")
    reading = await sources.read(reader, call, Window.of(reader, ZONE, late))
    assert reading is not None and len(reading.items) == 4
    [arguments] = asked
    assert (arguments["startTime"], arguments["endTime"], arguments["timeZone"]) == (
        "2026-12-28T00:00:00",
        "2027-01-05T00:00:00",
        "America/New_York",
    )


# --- mail ---------------------------------------------------------------------------------------


async def test_one_new_reply_among_fifty_threads_is_one_event_that_names_the_thread() -> None:
    first, seen = await _then("mail", None, _answer("mail"))
    assert first == [], "the first read only notes what is there"
    answer = _answer("mail")
    replied = answer["threads"].pop(31)
    replied["messageCount"] += 1
    replied["messages"][0] |= {"id": "message-31-b", "date": "2026-12-28T14:30:00Z"}
    answer["threads"].insert(0, replied)
    events, seen = await _then("mail", seen, answer)
    assert _told(events) == [("mail_changed", "mail:thread-31")]
    assert events[0].summary == "Feed order 31" and events[0].tainted
    assert events[0].occurred_at == datetime(2026, 12, 28, 14, 30, tzinfo=UTC)
    assert "SECRET BODY" not in json.dumps(seen.dump())
    assert (await _then("mail", seen, answer))[0] == []


async def test_order_labels_and_counts_say_nothing() -> None:
    _, seen = await _then("mail", None, _answer("mail"))
    answer = _answer("mail")
    answer["threads"].reverse()
    answer["resultCountEstimate"] = "7"
    for thread in answer["threads"]:
        thread["messages"][0]["labelIds"] = ["INBOX", "STARRED"]
        thread["messageCount"] += 1
    assert (await _then("mail", seen, answer))[0] == []


async def test_an_older_thread_that_comes_into_view_is_not_new() -> None:
    _, seen = await _then("mail", None, _answer("mail"))
    answer = _answer("mail")
    del answer["threads"][:2]  # the person deleted two, so two older ones fill the page
    older = copy.deepcopy(answer["threads"][-1])
    older["id"] = "thread-90"
    older["messages"][0] |= {"id": "message-90-a", "date": "2026-12-20T08:00:00Z"}
    new = copy.deepcopy(older)
    new["id"] = "thread-91"
    new["messages"][0] |= {"id": "message-91-a", "date": "2026-12-28T14:50:00Z"}
    answer["threads"] += [older, new]
    events, _ = await _then("mail", seen, answer)
    assert _told(events) == [("mail_new", "mail:thread-91")], "and nothing is gone"


# --- calendar -----------------------------------------------------------------------------------


async def test_a_moved_meeting_is_one_event_and_an_unchanged_calendar_is_none() -> None:
    first, seen = await _then("calendar", None, _answer("calendar"))
    assert first == []
    answer = _answer("calendar")
    for event in answer["events"]:
        event |= {"updated": "2026-12-28T10:00:00Z", "colorId": "4", "description": "Other words"}
    answer["events"][3]["attendees"][0]["responseStatus"] = "accepted"
    answer["events"].reverse()
    same, seen = await _then("calendar", seen, answer)
    assert same == []
    answer = _answer("calendar")
    answer["events"][1]["start"]["dateTime"] = "2026-12-30T14:00:00-05:00"
    answer["events"][1]["end"]["dateTime"] = "2026-12-30T15:00:00-05:00"
    events, seen = await _then("calendar", seen, answer)
    assert _told(events) == [("calendar_changed", "calendar:vet")]
    assert events[0].summary == ("Vet visit, was at 2026-12-29T19:00Z, now at 2026-12-30T19:00Z")
    # Moved back, it is news again.
    back, _ = await _then("calendar", seen, _answer("calendar"), now=NOW + timedelta(minutes=5))
    assert _told(back) == [("calendar_changed", "calendar:vet")]


async def test_the_same_moment_written_in_another_zone_is_no_change() -> None:
    _, seen = await _then("calendar", None, _answer("calendar"))
    answer = _answer("calendar")
    for event in answer["events"]:
        for edge in ("start", "end"):
            if "dateTime" in event[edge]:
                moment = datetime.fromisoformat(event[edge]["dateTime"]).astimezone(UTC)
                event[edge]["dateTime"] = moment.isoformat()
    assert (await _then("calendar", seen, answer))[0] == []


@pytest.mark.parametrize("how", ["removed", "cancelled"])
async def test_a_removed_meeting_is_gone_once(how: str) -> None:
    _, seen = await _then("calendar", None, _answer("calendar"))
    answer = _answer("calendar")
    if how == "removed":
        del answer["events"][1]
    else:
        answer["events"][1]["status"] = "cancelled"
    events, seen = await _then("calendar", seen, answer)
    assert _told(events) == [("calendar_gone", "calendar:vet")]
    assert (await _then("calendar", seen, answer))[0] == []


async def test_a_day_that_passes_and_a_day_that_comes_into_view_say_nothing() -> None:
    _, seen = await _then("calendar", None, _answer("calendar"))
    answer = _answer("calendar")
    far = copy.deepcopy(answer["events"][3])
    far |= {"id": "far", "start": {"dateTime": "2027-01-05T09:00:00-05:00"}}
    soon = copy.deepcopy(answer["events"][3])
    soon |= {"id": "soon", "start": {"dateTime": "2027-01-04T09:00:00-05:00"}}
    answer["events"] = [*answer["events"][1:], far, soon]  # yesterday's check is not listed anymore
    events, _ = await _then("calendar", seen, answer, now=NOW + timedelta(days=1))
    assert _told(events) == [("calendar_new", "calendar:soon")]


# --- reads that fail or stop short --------------------------------------------------------------


async def test_a_failed_read_says_nothing_at_all() -> None:
    page = _answer("calendar") | {"nextPageToken": "page-2"}
    refused = {"isError": True, "content": [{"type": "text", "text": "Not now."}]}
    prose = {"isError": False, "content": [{"type": "text", "text": "I found four events."}]}
    for answers in ((refused,), (prose,), (page, refused)):
        assert await _read("calendar", *answers) is None
    with pytest.raises(TimeoutError):
        await _read("calendar", page, TimeoutError())


async def test_a_partial_read_never_says_that_something_is_gone() -> None:
    _, seen = await _then("calendar", None, _answer("calendar"))
    short = _answer("calendar")
    short["events"] = short["events"][:1]
    pages: list[dict[str, Any]] = [short | {"nextPageToken": "more"}] * _reader("calendar").pages
    unreadable = _answer("calendar")
    unreadable["events"] = [unreadable["events"][0], {"id": "vet"}, {"summary": "No id"}]
    missing = _answer("calendar")
    del missing["events"]
    for answers in (pages, [unreadable], [missing]):
        events, kept = await _then("calendar", seen, *answers)
        assert events == []
        assert kept.items == seen.items
        assert (await _then("calendar", kept, _answer("calendar")))[0] == [], "nor that it is new"


async def test_every_page_is_read() -> None:
    whole = _answer("calendar")
    one, two = copy.deepcopy(whole), copy.deepcopy(whole)
    one["events"], one["nextPageToken"] = whole["events"][:2], "page-2"
    two["events"] = whole["events"][2:]
    _, seen = await _then("calendar", None, one, two)
    assert (await _then("calendar", seen, whole))[0] == []


async def test_another_account_starts_over_instead_of_reporting_all_of_it() -> None:
    _, seen = await _then("mail", None, _answer("mail"))
    other = _answer("mail")
    for thread in other["threads"]:
        thread["id"] = "other-" + thread["id"]
    events, seen = await _then("mail", seen, other)
    assert events == [] and len(seen.items) == 50
    reading = await _read("mail", _answer("mail"))
    assert reading is not None
    assert sources.compare(_reader("mail"), TOOL, "new sign-in", seen, reading, NOW)[0] == []
