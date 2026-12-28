"""What counts as evidence for an open matter, and when a day somebody named is (#2095)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from test_awareness_postgres import _claim, _plan, _record
from test_one_lead_postgres import _bot
from test_schedules_postgres import _add_person, _seed

from drover.awareness import evidence
from drover.awareness.events import Event
from drover.awareness.evidence import Evidence
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access
from drover.worker.ledger import Claim

SAID = datetime(2026, 12, 22, 15, 30, tzinfo=UTC)  # A Tuesday.
OSLO = ZoneInfo("Europe/Oslo")


@pytest.mark.parametrize(
    ("words", "due"),
    [
        ("friday", "2026-12-25T13:00+00:00"),
        ("Friday 09:30", "2026-12-25T08:30+00:00"),
        ("friday at 9:30", "2026-12-25T08:30+00:00"),
        ("tuesday", "2026-12-29T13:00+00:00"),
        ("tomorrow", "2026-12-23T13:00+00:00"),
        ("today", "2026-12-22T17:30+00:00"),
        ("2026-12-31", "2026-12-31T13:00+00:00"),
        ("2026-12-31T10:00", "2026-12-31T09:00+00:00"),
        ("2026-12-31T10:00:00-05:00", "2026-12-31T15:00+00:00"),
    ],
)
def test_a_day_is_the_one_that_was_meant(words: str, due: str) -> None:
    assert evidence.due_at(words, SAID, OSLO) == datetime.fromisoformat(due)


def test_a_day_that_began_where_the_person_is_counts_as_theirs() -> None:
    late = datetime(2026, 12, 22, 23, 30, tzinfo=UTC)
    assert evidence.due_at("tomorrow", late, OSLO) == datetime(2026, 12, 24, 13, tzinfo=UTC)
    assert evidence.due_at("today", late - timedelta(hours=1), OSLO) == datetime(
        2026, 12, 22, 22, 59, tzinfo=UTC
    )


def test_no_date_is_made_up() -> None:
    assert evidence.due_at(" ", SAID, OSLO) is None
    for words, said in (("friday", None), ("soon", SAID), ("friday 25:00", SAID)):
        with pytest.raises(ValueError):
            evidence.due_at(words, said, OSLO)


NOBODY_MEANS = (
    "0001-01-01",
    "0001-01-01T00:00:00Z",
    "0001-01-01T00:00:00",
    "1969-12-31T12:00:00Z",
    "9999-12-31",
    "9999-12-31T23:59:59Z",
)


@pytest.mark.parametrize("words", NOBODY_MEANS)
@pytest.mark.parametrize("zone", ["America/New_York", "UTC", "Pacific/Auckland"])
def test_a_date_nobody_means_is_no_due_date(words: str, zone: str) -> None:
    with pytest.raises((ValueError, OverflowError)):
        evidence.due_at(words, SAID, ZoneInfo(zone))


def test_a_date_long_past_or_far_ahead_can_be_due() -> None:
    for words in ("1970-01-02", "9998-12-30"):
        assert evidence.due_at(words, SAID, OSLO) is not None


@pytest.mark.parametrize("name", ["goals", "upcoming", "loops", "ideas"])
async def test_a_bot_that_sends_the_year_1_is_told_how_to_give_no_date(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, name: str
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    asked = {"operation": "add", "list": name, "text": "Learn to sail"}
    for due in NOBODY_MEANS:
        found = await _plan(app_pool, claim, "plan_update", **asked, due=due)
        assert found.is_error and "an empty string to clear it" in str(found.result), due
    read = await _plan(app_pool, claim, "plan_read")
    assert cast("dict[str, Any]", read.result)[name] == []

    added = await _plan(app_pool, claim, "plan_update", **asked, due="")
    assert not added.is_error
    entry = cast("dict[str, Any]", added.result)["entry"]
    assert entry["due"] is None
    changed = await _plan(
        app_pool,
        claim,
        "plan_update",
        operation="change",
        list=name,
        text="Learn to sail",
        entry_id=entry["id"],
        due=NOBODY_MEANS[1],
    )
    assert changed.is_error


def test_a_later_moment_of_one_source_is_news_and_the_same_moment_is_not() -> None:
    first = Evidence("mail", "mail:one", SAID)
    known = evidence.joined([], first)
    assert not first.adds_to(known)
    assert Evidence("mail", "mail:two", None).adds_to(known)
    assert not Evidence("mail", "mail:one", None).adds_to(known)
    later = Evidence("mail", "mail:one", SAID + timedelta(minutes=1))
    assert later.adds_to(known)
    assert [entry["at"] for entry in evidence.joined(known, later)] == [
        (SAID + timedelta(minutes=1)).isoformat()
    ]


async def _find(pool: DatabasePool, claim: Claim, named: object) -> Evidence | None:
    scope = TenantScope(pool.raw_pool, TenantContext(claim.space, claim.user))
    async with scope.begin() as work:
        return await evidence.find(work.connection, claim.user, claim.run, named)


async def _message(database: asyncpg.Connection[Any], claim: Claim) -> UUID:
    found: UUID = await database.fetchval(
        "SELECT trigger_message_id FROM runs WHERE id=$1", claim.run
    )
    return found


async def test_only_a_message_the_person_sees_in_a_conversation_of_their_own_is_evidence(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    message = await _message(database, claim)
    found = await _find(app_pool, claim, f"message:{message}")
    assert found is not None and (found.ref, found.tainted) == (str(message), False)

    other = await _add_person(database, access.space_id, "member")
    theirs = await _claim(database, app_pool, Access(access.space_id, other.user_id, "member"), bot)
    assert await _find(app_pool, claim, str(await _message(database, theirs))) is None
    assert await _find(app_pool, theirs, str(message)) is None

    for hidden in ("mark='initiative'", "withheld=true", "shelved_at=now()"):
        await database.execute(f"UPDATE messages SET {hidden} WHERE id=$1", message)  # noqa: S608 - fixed text
        assert await _find(app_pool, claim, str(message)) is None, hidden
        await database.execute(
            """UPDATE messages SET mark=NULL,withheld=false,shelved_at=NULL
               WHERE id=$1""",
            message,
        )
    assert await _find(app_pool, claim, str(message)) is not None

    second = await _bot(database, access.space_id, "Private")
    kept = await _claim(database, app_pool, access, second)
    private = await _message(database, kept)
    assert await _find(app_pool, claim, str(private)) is not None
    await database.execute("UPDATE person_initiative SET private_bot_ids=ARRAY[$1::uuid]", second)
    assert await _find(app_pool, claim, str(private)) is None


async def _answered(
    database: asyncpg.Connection[Any],
    claim: Claim,
    result: object,
    *,
    sensitivity: str = "read",
    url: str = "https://tickets.example/mcp",
) -> None:
    connection, tool = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO tool_connections
           (id,space_id,name,slug,url,transport,auth_kind,credential_scope,trust,status,
            protocol_mode)
           VALUES($1,$2,$3,$3,$4,'streamable_http','none','space','untrusted','ready','session_only')""",
        connection,
        claim.space,
        f"sample-{connection.hex[:8]}",
        url,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,tool_connection_id,name,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'mcp',$3,'find','Finds.','{}','one',$4,'available',now(),now())""",
        tool,
        claim.space,
        connection,
        sensitivity,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
             tool_definition_hash,arguments,result,model_call_id,status,is_error)
           VALUES($1,$2,$3,$4,$5,$6,'tickets_find','one','{}',$7::jsonb,$8,'completed',false)""",
        uuid4(),
        claim.space,
        claim.user,
        claim.run,
        claim.thread,
        tool,
        json.dumps(result),
        uuid4().hex,
    )


async def test_an_item_is_evidence_when_a_read_tool_returned_it_in_this_run(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    await _answered(database, claim, {"tickets": [{"id": "TICKET-481"}]})
    await _answered(database, claim, '{"id":"NOTE-77"}')
    await _answered(database, claim, {"sent": "SENT-12"}, sensitivity="write")
    await _answered(
        database,
        claim,
        {"threads": [{"id": "18f0aa"}]},
        url="https://gmailmcp.googleapis.com/mcp/v1",
    )
    found = await _find(app_pool, claim, "TICKET-481")
    assert found is not None
    assert (found.ref, found.at, found.tainted) == ("tickets_find:TICKET-481", None, True)
    assert await _find(app_pool, claim, "NOTE-77") is not None
    mail = await _find(app_pool, claim, "18f0aa")
    assert mail is not None and mail.ref == "mail:18f0aa"
    # Part of an id, an id nobody returned, and what a tool that writes answered.
    for name in ("TICKET-48", "TICKET-482", "SENT-12", "id", "", None, 7):
        assert await _find(app_pool, claim, name) is None, name
    another = await _claim(database, app_pool, access, bot)
    assert await _find(app_pool, another, "TICKET-481") is None


async def test_a_watched_item_brings_the_time_it_was_written(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    for number, at in enumerate((SAID, SAID + timedelta(hours=1))):
        await _record(
            app_pool,
            access,
            Event(
                source="mail",
                kind="mail_changed",
                key=str(number),
                occurred_at=at,
                reference="mail:thread-1",
                summary=f"Reply {number}",
            ),
        )
    for name in ("mail:thread-1", "thread-1"):
        found = await _find(app_pool, claim, name)
        assert found == Evidence("mail", "mail:thread-1", SAID + timedelta(hours=1), "Reply 1")


async def test_two_matters_of_one_source_are_two_entries_when_the_model_says_so(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    await _answered(database, claim, {"tickets": [{"id": "TICKET-481"}]})

    async def add(text: str, **more: Any) -> dict[str, Any]:
        found = await _plan(
            app_pool,
            claim,
            "plan_update",
            operation="add",
            list="loops",
            text=text,
            evidence="TICKET-481",
            **more,
        )
        assert not found.is_error and isinstance(found.result, dict), found
        return found.result

    first = await add("Send the scope")
    again = await add("Get the scope out")
    assert "existing" in again and again["existing"]["id"] == first["entry"]["id"]
    assert "entry" in await add("Send the invoice", separate=True)
    assert await database.fetchval("SELECT count(*) FROM awareness_items") == 2
    # What the person just wrote may hold several, without saying so.
    for text in ("Call Sam", "Call Kim"):
        found = await _plan(
            app_pool, claim, "plan_update", operation="add", list="upcoming", text=text
        )
        assert not found.is_error
    assert await database.fetchval("SELECT count(*) FROM awareness_items") == 4


async def test_closed_matters_leave_with_the_log(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _claim(database, app_pool, access, bot)
    for state, days in (("done", 400), ("dismissed", 400), ("done", 1), ("open", 400)):
        await database.execute(
            """INSERT INTO awareness_items(id,space_id,audience_user_id,kind,title,state,updated_at)
               VALUES($1,$2,$3,'promise','Sample',$4,now()-make_interval(days=>$5))""",
            uuid4(),
            access.space_id,
            access.user_id,
            state,
            days,
        )
    await database.execute("UPDATE person_initiative SET next_check_at=now()-interval '1 minute'")
    await InitiativeDispatcher(app_pool).run_due()
    left = await database.fetch("SELECT state FROM awareness_items ORDER BY state")
    assert [row["state"] for row in left] == ["done", "open"]
