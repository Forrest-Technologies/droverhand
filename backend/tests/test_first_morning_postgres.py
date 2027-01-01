"""A new person gets a useful morning brief without opening settings (#2091)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from test_one_lead_postgres import _bot, _migrate
from test_schedules_postgres import _add_person, _seed

from drover import schema
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.schedules import initiative as words
from drover.schedules.contracts import (
    DailyBudgetBody,
    InitiativeKindsBody,
    QuietHoursBody,
    SetInitiativeLeadRequest,
    UpdateInitiativeRequest,
)
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Initiative
from drover.threads.service import Threads

NEW_YORK = "America/New_York"
MIGRATION = "20261225140000_FirstMorning"


async def _write(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    access: Access,
    bot: UUID,
    time_zone: str | None = NEW_YORK,
) -> UUID:
    """A private message that starts a turn, as a device sends it. Answers the conversation."""
    await database.execute("UPDATE runs SET status='completed'")
    threads = Threads(pool, access.space_id, access.user_id)
    thread = UUID(str((await threads.create(bot, main=True))["id"]))
    await threads.send(thread, "Hello", True, time_zone=time_zone)
    return thread


async def _row(database: asyncpg.Connection[Any], user: UUID) -> dict[str, Any]:
    row = await database.fetchrow("SELECT * FROM person_initiative WHERE audience_user_id=$1", user)
    assert row is not None
    return dict(row) | {"zone": json.loads(row["quiet_hours"])["time_zone"]}


async def _deliver(database: asyncpg.Connection[Any], pool: DatabasePool) -> None:
    await database.execute(
        """UPDATE person_initiative SET next_outreach_at=now()-interval '1 second'
           WHERE next_outreach_at IS NOT NULL"""
    )
    await InitiativeDispatcher(pool).run_due()


async def _introductions(database: asyncpg.Connection[Any]) -> list[str]:
    rows = await database.fetch(
        """SELECT m.parts::text FROM initiative_outreach o JOIN messages m ON m.id=o.message_id
           WHERE o.ref='introduction'"""
    )
    return [json.loads(row["parts"])[0]["text"] for row in rows]


def _settings(level: str = "draft", zone: str = NEW_YORK) -> UpdateInitiativeRequest:
    return UpdateInitiativeRequest(
        level=level,
        sources=["conversations"],
        quietHours=QuietHoursBody(start="22:00", end="06:00", timeZone=zone),
        briefTime="09:30",
        dailyBudget=DailyBudgetBody(cost=None, tokens=None),
        actAfterUntrusted="ask",
        kinds=InitiativeKindsBody(morningBrief=True, headsUp=True, readyDraft=True),
        dreamApply="review",
    )


# --- the first brief ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # A Tuesday evening, a Friday after eight, a Saturday and a Sunday, in New York.
        ("2026-12-01T19:00-05:00", "2026-12-02T08:00-05:00"),
        ("2026-12-04T08:00-05:00", "2026-12-07T08:00-05:00"),
        ("2026-12-05T10:00-05:00", "2026-12-07T08:00-05:00"),
        ("2026-12-06T23:30-05:00", "2026-12-07T08:00-05:00"),
        # Before eight on a weekday it is still today's.
        ("2026-12-01T07:59-05:00", "2026-12-01T08:00-05:00"),
        # The clocks change on Sunday 14 March and Sunday 7 November 2027.
        ("2027-03-12T12:00-05:00", "2027-03-15T08:00-04:00"),
        ("2027-11-05T12:00-04:00", "2027-11-08T08:00-05:00"),
    ],
)
def test_the_first_brief_is_at_eight_on_the_next_weekday(now: str, expected: str) -> None:
    found = words.first_brief(NEW_YORK, datetime.fromisoformat(now))
    assert found == datetime.fromisoformat(expected)


@pytest.mark.parametrize("name", [None, "", "Not/AZone", "../../etc/passwd", "America", "x" * 5000])
def test_a_zone_the_server_does_not_know_is_none(name: str | None) -> None:
    assert words.device_zone(name) is None


async def test_one_message_sets_the_brief_and_quiet_hours_where_the_device_is(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _write(database, app_pool, access, bot)
    row = await _row(database, access.user_id)
    assert (row["zone"], row["zone_known"], row["level"]) == (NEW_YORK, True, "draft")
    brief = row["next_brief_at"].astimezone(ZoneInfo(NEW_YORK))
    assert brief.time() == time(8) and brief.weekday() < 5
    assert row["next_brief_at"] == words.first_brief(NEW_YORK, datetime.now(UTC))
    assert row["next_check_at"] > datetime.now(UTC)


async def test_a_device_that_names_no_zone_still_posts_and_the_next_one_that_does_is_taken(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _write(database, app_pool, access, bot, None)
    row = await _row(database, access.user_id)
    assert (row["zone"], row["zone_known"]) == ("UTC", False)
    assert row["next_brief_at"] == words.first_brief("UTC", datetime.now(UTC))
    # The settings show the asking device's zone until one is kept.
    shown = await Initiative(app_pool, DEFAULT).get_person(access, "Europe/Paris")
    assert shown.quietHours.timeZone == "Europe/Paris"

    await _write(database, app_pool, access, bot, "Europe/Paris")
    row = await _row(database, access.user_id)
    assert (row["zone"], row["zone_known"]) == ("Europe/Paris", True)
    assert row["next_brief_at"] == words.first_brief("Europe/Paris", datetime.now(UTC))


async def test_a_kept_zone_is_not_replaced_by_a_device_elsewhere(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _write(database, app_pool, access, bot)
    first = await _row(database, access.user_id)
    await _write(database, app_pool, access, bot, "Asia/Tokyo")
    assert await _row(database, access.user_id) == first

    # UTC is a choice too, once a person saved it.
    initiative = Initiative(app_pool, DEFAULT)
    await initiative.set_person(access, _settings(zone="UTC"))
    await _write(database, app_pool, access, bot, "Asia/Tokyo")
    await initiative.pause_person(access, True, "Asia/Tokyo")
    await initiative.lead(access, SetInitiativeLeadRequest(botId=bot, timeZone="Asia/Tokyo"))
    row = await _row(database, access.user_id)
    assert row["zone"] == "UTC" and row["brief_time"] == time(9, 30)


async def test_a_message_in_a_shared_conversation_or_to_a_barred_bot_enrolls_nobody(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await database.execute("UPDATE bots SET initiative_allowed=false")
    await _write(database, app_pool, access, bot)
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 0


# --- the introduction -----------------------------------------------------------------------------


async def test_the_lead_says_once_what_it_does(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    thread = await _write(database, app_pool, access, bot)
    # It comes after the answer to the first message had time to arrive.
    waits = (await _row(database, access.user_id))["next_outreach_at"] - datetime.now(UTC)
    assert timedelta(seconds=30) < waits <= timedelta(minutes=1)

    await asyncio.gather(_deliver(database, app_pool), asyncio.sleep(0))
    [said] = await _introductions(database)
    assert "lead bot" in said and "On weekdays at 08:00" in said
    assert "5.00 in the price list's currency" in said
    assert "tools you've already allowed" in said
    outreach = await database.fetchrow("SELECT * FROM initiative_outreach")
    assert outreach is not None and outreach["push_at"] is None

    [shown] = [
        message
        for message in await Threads(app_pool, access.space_id, access.user_id).messages(thread)
        if message.get("outreach")
    ]
    card = shown["outreach"]
    assert isinstance(card, dict) and card["introduction"] == {"on": True}

    # Not again: another message, another device, another lead.
    await _write(database, app_pool, access, bot, "Asia/Tokyo")
    await Initiative(app_pool, DEFAULT).lead(
        access, SetInitiativeLeadRequest(botId=second, timeZone=None)
    )
    await _write(database, app_pool, access, second)
    await database.execute("UPDATE person_initiative SET next_outreach_at=now()")
    await _deliver(database, app_pool)
    assert len(await _introductions(database)) == 1


async def test_two_deliveries_at_the_same_time_introduce_the_lead_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _write(database, app_pool, access, bot)
    await database.execute("UPDATE person_initiative SET next_outreach_at=now()")
    dispatcher = InitiativeDispatcher(app_pool)
    await asyncio.gather(*(dispatcher.run_due() for _ in range(3)))
    assert len(await _introductions(database)) == 1


async def test_each_person_is_introduced_in_their_own_conversation(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    member = await _add_person(database, access.space_id, "member")
    other = Access(access.space_id, member.user_id, "member")
    await _write(database, app_pool, access, bot)
    await _write(database, app_pool, other, bot, "Asia/Tokyo")
    await _deliver(database, app_pool)
    owners = await database.fetch(
        """SELECT o.audience_user_id AS person,t.owner_user_id AS owner,m.audience_user_id AS reader
           FROM initiative_outreach o JOIN messages m ON m.id=o.message_id
           JOIN threads t ON t.id=m.thread_id"""
    )
    assert {tuple(row) for row in owners} == {
        (person, person, person) for person in (access.user_id, other.user_id)
    }


async def test_turning_it_off_stops_checks_and_briefs_at_once_and_the_card_says_so(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    thread = await _write(database, app_pool, access, bot)
    await _deliver(database, app_pool)
    await Initiative(app_pool, DEFAULT).set_person(access, _settings("off"))
    row = await _row(database, access.user_id)
    assert row["next_check_at"] is None and row["next_brief_at"] is None
    await _write(database, app_pool, access, bot)
    assert await InitiativeDispatcher(app_pool).run_due() == 0
    row = await _row(database, access.user_id)
    assert (row["level"], row["next_brief_at"]) == ("off", None)
    cards = [
        message["outreach"]
        for message in await Threads(app_pool, access.space_id, access.user_id).messages(thread)
        if message.get("outreach")
    ]
    assert [card["introduction"] for card in cards if isinstance(card, dict)] == [{"on": False}]


async def test_a_person_who_turned_it_off_first_is_not_introduced(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _write(database, app_pool, access, bot)
    await Initiative(app_pool, DEFAULT).set_person(access, _settings("off"))
    await _deliver(database, app_pool)
    assert await _introductions(database) == []


# --- the upgrade ----------------------------------------------------------------------------------


async def test_the_upgrade_keeps_saved_zones_and_leaves_untouched_rows_to_the_next_message(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    access, bot = await _seed(database)
    saved = (await _add_person(database, access.space_id, "member")).user_id
    off = (await _add_person(database, access.space_id, "member")).user_id
    await database.execute(
        """ALTER TABLE person_initiative DROP COLUMN zone_known, DROP COLUMN introduced_at;
           DELETE FROM sys.python_migrations WHERE migration_id='20261225140000_FirstMorning'"""
    )
    for user, level, brief in (
        (access.user_id, "draft", None),
        (saved, "draft", datetime(2030, 1, 1, tzinfo=UTC)),
        (off, "off", None),
    ):
        await database.execute(
            """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,next_brief_at)
               VALUES($1,$2,$3,$4,$5)""",
            access.space_id,
            bot,
            user,
            level,
            brief,
        )
    await _migrate(database)
    assert MIGRATION in schema.PYTHON_MIGRATIONS
    rows = {user: await _row(database, user) for user in (access.user_id, saved, off)}
    assert [row["zone_known"] for row in rows.values()] == [False, True, True]
    assert [row["introduced_at"] is None for row in rows.values()] == [True, False, False]
    assert await database.fetchval(
        "SELECT relforcerowsecurity FROM pg_class WHERE relname='person_initiative'"
    )

    for user in (access.user_id, saved, off):
        await _write(database, app_pool, Access(access.space_id, user, "member"), bot)
    after = {user: await _row(database, user) for user in rows}
    assert after[access.user_id]["zone"] == NEW_YORK
    assert after[access.user_id]["next_brief_at"] is not None
    assert after[saved]["zone"] == after[off]["zone"] == "UTC"
    assert after[saved]["next_brief_at"] == rows[saved]["next_brief_at"]
    assert after[off]["next_brief_at"] is None


def test_the_introduction_uses_the_price_list_currency() -> None:
    from decimal import Decimal

    said = words.introduction("suggest", None, Decimal("7.5"), None)
    assert said.split("\n\n")[-1] == (
        "The daily limit for this background work is 7.50 in the price list's currency."
    )


def test_the_introduction_says_only_what_holds() -> None:
    from decimal import Decimal

    assert "daily limit" not in words.introduction("suggest", None, None, None)
    assert "draft" not in words.introduction("suggest", None, None, None)
    tokens = words.introduction("draft", None, Decimal(5), 5000)
    assert "5,000 tokens" in tokens and "5.00" not in tokens
    assert "weekdays" not in words.introduction("draft", None, Decimal(5), None)
    assert str(uuid4()) not in words.introduction("act", time(8), None, None)
