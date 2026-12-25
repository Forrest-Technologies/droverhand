"""When an open matter is looked at again, and what is said when something never came (#2101).

The scenarios are offline, with a scripted model. ``scenario_world`` says how they work."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from scenario_world import (
    ACCOUNT,
    NOTHING,
    Say,
    Scenario,
    Use,
    given,
    raises,
    scenario_world,
    weekday,
)
from test_watched_sources_postgres import POLICY

from drover.awareness import checks
from drover.awareness import sources as watched
from drover.data import DatabasePool
from drover.policy import Policy
from drover.schedules.dispatch import InitiativeDispatcher

SCOPE = "thread-scope"
READ_MAIL = Use("search_threads")
ASK_FOR_IT = Use("send_message", {"threadId": SCOPE, "body": "Hi, is the scope on its way?"})


@pytest.fixture
async def scenario(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Scenario]:
    async with scenario_world(database, app_pool, monkeypatch) as found:
        yield found


def _expects(due: str) -> Use:
    return Use(
        "plan_update",
        {
            "operation": "add",
            "list": "loops",
            "text": "The signed scope",
            "due": due,
            "evidence": f"mail:{SCOPE}",
            "owed_by": "Sample client",
        },
    )


def _look(item: UUID, when: str, reason: str = "whether it came") -> Use:
    return Use("plan_look_again", {"entry_id": str(item), "when": when, "reason": reason})


async def _promised(scenario: Scenario, due: str | None = None) -> asyncpg.Record:
    """On a Tuesday a client writes that the signed scope comes by Friday, and the lead notes it."""
    friday = due or weekday(datetime.now(UTC), 3)
    scenario.mail(SCOPE, f"You'll have the signed scope {friday}")
    assert await scenario.check(_expects(friday), NOTHING)
    return await scenario.item()


async def _notes(scenario: Scenario) -> asyncpg.Record:
    """A matter of the person's own without a due time."""
    await scenario.chat(
        "I need to sort out the scope with the client",
        Use("plan_update", {"operation": "add", "list": "loops", "text": "Sort out the scope"}),
        Say("Noted."),
    )
    assert await scenario.check(NOTHING)
    return await scenario.item()


async def test_the_signed_scope_that_never_came_is_one_message_with_a_draft(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    assert item["next_check_at"] == item["due_at"]
    assert item["due_at"].astimezone(UTC).time() == time(14)
    calls = scenario.model_calls
    for _ in range(2):
        await scenario.later(timedelta(days=1))
        assert not await scenario.check()
    assert scenario.model_calls == calls

    await scenario.until_due()
    await scenario.check(READ_MAIL, ASK_FOR_IT)
    sent = given(scenario.sent[calls])
    assert "Started because something was expected and not seen." in sent
    assert f'has not been seen ref="{item["id"]}" "The signed scope"' in sent
    [told] = await scenario.told()
    assert told.startswith("Still open: The signed scope. It was due ")
    assert "I prepared a reply for you to check." in told
    assert "From your mail on " in told and "You'll have the signed scope" in told
    assert (ACCOUNT, "send_message") not in scenario.sources.server.read

    # It is said once, however long it stays open.
    for _ in range(3):
        await scenario.later(timedelta(hours=1))
        assert not await scenario.check()
    # The draft nobody answered starts a pass, and that one has nothing new to say either.
    await scenario.later(timedelta(hours=2))
    await scenario.check(
        READ_MAIL, raises("open_loop", "The scope is still missing.", str(item["id"]))
    )
    assert len(await scenario.told()) == 1
    assert await scenario.reasons() == ["looked", "raised_with_draft", "already_raised"]


async def test_the_signed_scope_that_came_on_thursday_is_silent_on_friday(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    await scenario.later(timedelta(days=2))
    scenario.mail(SCOPE, "Re: Here is the signed scope")
    came = {"operation": "remove", "list": "loops", "entry_id": str(item["id"])}
    await scenario.check(Use("plan_update", came | {"evidence": f"mail:{SCOPE}"}), NOTHING)

    calls = scenario.model_calls
    await scenario.later(timedelta(days=1, hours=16))
    assert not await scenario.check()
    assert scenario.model_calls == calls
    assert await scenario.told() == []
    assert await scenario.reasons() == ["closed"]
    assert (await scenario.item())["next_check_at"] is None


async def test_news_that_no_pass_has_read_is_judged_before_it_counts_as_missing(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    await scenario.until_due()
    scenario.mail(SCOPE, "Re: Here is the signed scope")
    calls = scenario.model_calls
    came = {"operation": "remove", "list": "loops", "entry_id": str(item["id"])}
    await scenario.check(Use("plan_update", came | {"evidence": f"mail:{SCOPE}"}), NOTHING)
    started = given(scenario.sent[calls])
    assert "Started because something happened" in started
    assert "has not been seen" not in started
    await scenario.later(timedelta(hours=2))
    assert not await scenario.check()
    assert await scenario.told() == []
    assert await scenario.reasons() == ["news_first", "closed"]


async def test_a_mailbox_that_cannot_be_read_never_means_that_it_did_not_arrive(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    await scenario.until_due()
    calls = scenario.model_calls
    server = scenario.sources.server
    server.failing = True
    for _ in range(2):
        assert not await scenario.check()
        await scenario.later(timedelta(minutes=61))
    assert scenario.model_calls == calls
    assert await scenario.told() == []

    # It can be read again, and only then it counts.
    server.failing = False
    late = raises("open_loop", "The signed scope has not arrived.", str(item["id"]))
    await scenario.check(READ_MAIL, late)
    assert len(await scenario.told()) == 1
    assert await scenario.reasons() == ["unreadable", "unreadable", "looked", "raised"]


async def test_a_pass_that_did_not_read_the_mail_says_nothing_and_looks_again(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    await scenario.until_due()
    guess = {
        "candidates": [
            {"kind": "open_loop", "text": "It has not arrived.", "ref": str(item["id"])},
            {"kind": "heads_up", "text": "The signed scope has not arrived.", "ref": ""},
        ]
    }
    await scenario.check(Say(json.dumps(guess)))
    assert await scenario.told() == []
    assert await scenario.reasons() == ["looked", "not_read", "not_read", "not_read"]
    again = (await scenario.item())["next_check_at"]
    assert timedelta(minutes=58) < again - datetime.now(UTC) <= timedelta(minutes=60)

    # Nor does a reply that was prepared without looking tell the person that it is late.
    await scenario.later(timedelta(minutes=61))
    await scenario.check(ASK_FOR_IT)
    assert await scenario.told() == []


async def test_reading_labels_does_not_count_as_checking_the_mail(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stand-in shares a host with the calendar. Here it serves mail alone.
    mail = tuple(reader for reader in watched.readers() if reader.kind == "mail")
    monkeypatch.setattr(watched, "readers", lambda: mail)
    item = await _promised(scenario)
    sources = scenario.sources
    sources.server.answers[ACCOUNT, "list_labels"] = {"labels": []}
    labels = await sources.connect("list_labels")
    await sources.sign_in(labels, sources.access.user_id, ACCOUNT)
    await scenario.until_due()
    late = raises("open_loop", "The signed scope has not arrived.", str(item["id"]))
    await scenario.check(Use("list_labels"), late)
    assert (ACCOUNT, "list_labels") in sources.server.read
    assert await scenario.told() == []
    assert "not_read" in await scenario.reasons()


async def test_a_read_that_failed_inside_the_pass_is_no_read(scenario: Scenario) -> None:
    item = await _promised(scenario)
    await scenario.until_due()

    def fails(_: dict[str, Any]) -> dict[str, Any]:
        scenario.sources.server.failing = True
        return {}

    late = raises("open_loop", "The signed scope has not arrived.", str(item["id"]))
    await scenario.check(Use("search_threads", fails), late)
    assert await scenario.told() == []
    assert "not_read" in await scenario.reasons()


async def test_the_lead_looks_again_when_it_said_and_makes_no_routine(scenario: Scenario) -> None:
    await _notes(scenario)
    item = await scenario.item()
    await scenario.chat(
        "Let's see in two days",
        _look(
            item["id"], (datetime.now(UTC) + timedelta(days=2)).isoformat(), "the client's answer"
        ),
        Say("I'll look then."),
    )
    assert await scenario.check(NOTHING)
    set_for = (await scenario.item())["next_check_at"]
    assert timedelta(days=1, hours=23) < set_for - datetime.now(UTC) <= timedelta(days=2)
    assert await scenario.database.fetchval("SELECT count(*) FROM bot_schedules") == 0

    calls = scenario.model_calls
    await scenario.later(timedelta(days=1))
    assert not await scenario.check()
    await scenario.later(timedelta(days=1, minutes=1))
    assert await scenario.check(NOTHING)
    sent = given(scenario.sent[calls])
    assert "Started because you asked to look at something again." in sent
    assert '"Sort out the scope: the client\'s answer"' in sent
    assert (await scenario.item())["next_check_at"] is None
    await scenario.later(timedelta(days=1))
    assert not await scenario.check()


async def test_a_look_before_the_due_time_does_not_replace_the_one_at_it(
    scenario: Scenario,
) -> None:
    item = await _promised(scenario)
    due = item["due_at"]
    await scenario.chat(
        "Check on that tomorrow, and next week too",
        # The later one falls together with the look at the due time.
        _look(item["id"], (due + timedelta(days=4)).isoformat()),
        _look(item["id"], (datetime.now(UTC) + timedelta(days=1)).isoformat()),
        Say("I will."),
    )
    assert str(due.date()) in given(scenario.sent[-2])
    await scenario.check(NOTHING)
    await scenario.later(timedelta(days=1, minutes=5))
    await scenario.check(NOTHING)
    item = await scenario.item()
    assert item["next_check_at"] == item["due_at"] and item["check_reason"] is None


async def test_a_bot_that_asks_for_a_look_in_every_look_stops(scenario: Scenario) -> None:
    item = await _notes(scenario)
    soon = _look(item["id"], datetime.now(UTC).isoformat())
    await scenario.chat("Keep an eye on it", soon, Say("Yes."))
    await scenario.check(NOTHING)
    looks = 0
    for _ in range(8):
        await scenario.later(timedelta(minutes=61))
        if (await scenario.item())["next_check_at"] is None:
            assert not await scenario.check()
            continue
        looks += 1
        await scenario.check(soon, NOTHING)
    assert looks == checks.MOST_UNCHANGED
    assert "3 times and nothing changed" in given(scenario.sent[-1])
    assert await scenario.told() == []


async def test_a_day_holds_no_more_looks_than_the_limit(
    scenario: Scenario, database: asyncpg.Connection[Any]
) -> None:
    item = await _notes(scenario)
    row = dict(item)
    for number in range(4):
        await database.execute(
            """INSERT INTO awareness_items(id,space_id,audience_user_id,kind,title,next_check_at,check_reason)
               VALUES(gen_random_uuid(),$1,$2,'promise',$3,now()-interval '1 minute','more')""",
            row["space_id"],
            row["audience_user_id"],
            f"Matter {number}",
        )
    limited = Policy.resolve(overrides={"MaxLooksPerDay": "3"})
    found = await _take(scenario, limited)
    assert found.asked and not found.not_seen
    assert sorted(await scenario.reasons()) == ["enough_today", "looked", "looked", "looked"]
    left = await database.fetchval(
        "SELECT next_check_at FROM awareness_items WHERE next_check_at IS NOT NULL"
    )
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    assert left == midnight + timedelta(days=1)
    # The next check that day starts nothing more.
    assert not (await _take(scenario, limited)).asked


async def _take(scenario: Scenario, policy: Policy) -> checks.Found:
    settings = await scenario.database.fetchrow("SELECT * FROM person_initiative")
    assert settings is not None
    return await checks.take(
        scenario.database,
        policy,
        settings["space_id"],
        settings["audience_user_id"],
        settings["lead_bot_id"],
        ZoneInfo("UTC"),
        checks.Reach(frozenset({"mail"}), frozenset()),
        datetime.now(UTC),
    )


async def test_a_look_in_quiet_hours_waits_and_a_paused_person_gets_none(
    scenario: Scenario, database: asyncpg.Connection[Any]
) -> None:
    item = await _promised(scenario)
    await scenario.until_due()
    now = datetime.now(UTC)
    quiet: dict[str, str] = {
        "start": f"{now - timedelta(hours=1):%H:%M}",
        "end": f"{now + timedelta(hours=1):%H:%M}",
        "time_zone": "UTC",
    }
    before = await database.fetchval("SELECT quiet_hours::text FROM person_initiative")
    await database.execute("UPDATE person_initiative SET quiet_hours=$1::jsonb", json.dumps(quiet))
    assert not await scenario.check()
    # The dream that may begin in quiet hours is not what this is about.
    await database.execute("UPDATE runs SET status='completed' WHERE status='queued'")
    await database.execute(
        "UPDATE person_initiative SET quiet_hours=$1::jsonb,paused_until=now()+interval '1 hour'",
        before,
    )
    assert not await scenario.check()
    assert await scenario.reasons() == []

    await database.execute("UPDATE person_initiative SET paused_until=NULL")
    late = raises("open_loop", "The signed scope has not arrived.", str(item["id"]))
    await scenario.check(READ_MAIL, late)
    assert len(await scenario.told()) == 1


async def test_two_dispatchers_start_one_pass_and_a_restart_loses_no_look(
    scenario: Scenario, database: asyncpg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _promised(scenario)
    await scenario.until_due()
    await database.execute(
        """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',
           last_pass_at=last_pass_at-interval '2 hours'"""
    )

    def dispatcher() -> InitiativeDispatcher:
        return InitiativeDispatcher(scenario.world.pool, POLICY, vault=scenario.world.vault)

    # The server stops after it settled the look and before it committed.
    async def stops(*_: object) -> UUID:
        raise RuntimeError("stopped")

    with monkeypatch.context() as patch:
        patch.setattr("drover.schedules.dispatch._start_pass", stops)
        assert await dispatcher().run_due() == 0
    assert (await scenario.item())["next_check_at"] is not None
    assert await scenario.reasons() == []

    await database.execute("UPDATE person_initiative SET next_check_at=now()-interval '1 minute'")
    started = await asyncio.gather(*(dispatcher().run_due() for _ in range(4)))
    assert sum(started) == 1
    assert await scenario.reasons() == ["looked"]
    assert (
        await database.fetchval("SELECT count(*) FROM awareness_events WHERE source='checks'") == 1
    )


async def test_a_pass_that_failed_looks_once_more(
    scenario: Scenario, database: asyncpg.Connection[Any]
) -> None:
    item = await _promised(scenario)
    await scenario.until_due()
    found = await _take(scenario, POLICY)
    assert found.not_seen
    run = await database.fetchval("SELECT id FROM runs WHERE trigger='initiative' LIMIT 1")
    await database.execute("UPDATE awareness_events SET run_id=$1 WHERE source='checks'", run)
    again = datetime.now(UTC) + timedelta(hours=1)
    await checks.pass_failed(database, item["audience_user_id"], run, again)
    assert (await scenario.item())["next_check_at"] == again


async def test_only_the_lead_is_offered_a_look(scenario: Scenario) -> None:
    other = await scenario.another_bot("Second")
    for bot, offered in ((scenario.lead, True), (other, False)):
        await scenario.chat("Hello", Say("Hi."), bot=bot)
        names = [tool["function"]["name"] for tool in scenario.sent[-1]["tools"]]
        assert ("plan_look_again" in names) is offered
        assert "plan_update" in names


def test_what_was_only_said_in_a_chat_is_looked_for_in_the_mail() -> None:
    assert checks.needed(["conversation"], ["mail", "calendar"]) == {"mail"}
    assert checks.needed(["conversation"], ["calendar"]) == frozenset()
    assert checks.needed(["conversation", "mail"], []) == {"mail"}
