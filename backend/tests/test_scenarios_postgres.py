"""One step ahead, from what somebody wrote to what the person is told or spared (#2095).

Offline, with a scripted model. ``scenario_world`` says how it works."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from scenario_world import NOTHING, Say, Scenario, Use, given, raises, scenario_world, weekday

from drover.data import DatabasePool

SCOPE = "thread-scope"


@pytest.fixture
async def scenario(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Scenario]:
    async with scenario_world(database, app_pool, monkeypatch) as found:
        yield found


def _add(text: str, due: str, evidence: str = "", **more: Any) -> Use:
    return Use(
        "plan_update",
        {"operation": "add", "list": "loops", "text": text, "due": due}
        | ({"evidence": evidence} if evidence else {})
        | more,
    )


READ_MAIL = Use("search_threads")
"""The pass reads the mailbox again before it says that something is missing."""


def _expects(due: str) -> Use:
    return _add("The signed scope", due, f"mail:{SCOPE}", owed_by="Sample client")


async def test_a_promise_in_a_chat_is_due_the_next_day_where_the_person_is(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    zone = ZoneInfo("Pacific/Auckland")
    async with scenario_world(database, app_pool, monkeypatch, zone=zone.key) as scenario:
        message = await scenario.chat(
            "I'll send that tomorrow", _add("Send the scope", "tomorrow"), Say("Noted.")
        )
        item = await scenario.item()
        said = await database.fetchval("SELECT created_at FROM messages WHERE id=$1", message)
    assert item["kind"] == "promise" and not item["tainted"]
    [shown] = json.loads(item["evidence"])
    assert (shown["source"], shown["ref"]) == ("conversation", str(message))
    tomorrow = said.astimezone(zone).date() + timedelta(days=1)
    assert item["due_at"] == datetime.combine(tomorrow, time(14), zone)


async def test_a_client_who_promises_something_owes_it_and_the_words_stay_theirs(
    scenario: Scenario,
) -> None:
    friday = weekday(datetime.now(UTC), 3)
    scenario.mail(SCOPE, f"You'll have the signed scope {friday}")
    assert await scenario.check(_expects(friday.lower()), NOTHING)
    assert f'ref="mail:{SCOPE}"' in given(scenario.sent[0])
    item = await scenario.item()
    assert (item["kind"], item["owed_by"], item["tainted"]) == (
        "expectation",
        "Sample client",
        True,
    )
    due = datetime.combine(datetime.now(UTC).date() + timedelta(days=3), time(14), UTC)
    assert item["due_at"] == due
    assert await scenario.told() == []


async def test_a_day_is_counted_from_when_it_was_said_not_from_when_it_was_read(
    scenario: Scenario,
) -> None:
    # Written five days ago about the day three days later, and read only now.
    meant = datetime.now(UTC) - timedelta(days=2)
    scenario.mail(SCOPE, f"You'll have it {meant:%A}")
    await scenario.later(timedelta(days=5))
    await scenario.check(_expects(f"{meant:%A}"), NOTHING)
    assert (await scenario.item())["due_at"].date() == meant.date()


async def test_what_nothing_shows_is_not_kept_and_not_raised(scenario: Scenario) -> None:
    scenario.mail(SCOPE, "The scope")
    await scenario.check(
        _add("The signed scope", "friday"),
        _add("The signed scope", "friday", "mail:thread-made-up"),
        _add("The signed scope", "friday", "7f0c1f6e-7a35-4d0e-9d57-0d8c2f7f4a11"),
        raises("open_loop", "The signed scope is late.", "mail:thread-made-up"),
    )
    assert await scenario.items() == []
    assert await scenario.told() == []
    assert await scenario.reasons() == ["no_evidence"]


async def test_one_mail_three_bots_one_matter_and_one_message(scenario: Scenario) -> None:
    friday = weekday(datetime.now(UTC), 3)
    scenario.mail(SCOPE, f"You'll have the signed scope {friday}")
    await scenario.check(_expects(friday), NOTHING)
    for name in ("Second", "Third"):
        bot = await scenario.another_bot(name)
        await scenario.chat(
            "What did the client say?",
            _add("Client sends the scope", friday, SCOPE, owed_by="The client"),
            Say("They send it later this week."),
            bot=bot,
        )
    item = await scenario.item()
    assert item["title"] == "The signed scope"

    await scenario.until_due()
    late = raises("open_loop", "The signed scope has not arrived.", str(item["id"]))
    await scenario.check(READ_MAIL, late)
    [told] = await scenario.told()
    assert told.startswith("The signed scope has not arrived.\n\nFrom your mail on ")
    assert told.endswith(f': "You\'ll have the signed scope {friday}".')

    # Another bot leads now, and something else happens. The matter did not change.
    lead = await scenario.database.fetchval("SELECT id FROM bots WHERE name='Second'")
    await scenario.database.execute("UPDATE person_initiative SET lead_bot_id=$1", lead)
    await scenario.chat("Something else entirely", Say("Sure."))
    await scenario.check(
        raises("open_loop", "The scope is late. Shall I write to them?", str(item["id"]))
    )
    assert len(await scenario.told()) == 1
    assert await scenario.reasons() == ["looked", "raised", "already_raised"]


async def test_a_sent_reply_closes_the_promise_and_nothing_is_raised(scenario: Scenario) -> None:
    friday = weekday(datetime.now(UTC), 3)
    scenario.mail(SCOPE, "Could you send me the scope?")
    scenario.mail(SCOPE, f"Re: I'll send it {friday}", by_person=True)
    await scenario.check(_add("Send the scope", friday, f"mail:{SCOPE}"), NOTHING)
    item = await scenario.item()
    assert item["kind"] == "promise"

    await scenario.later(timedelta(days=2))
    scenario.mail(SCOPE, "Re: Here is the scope", by_person=True)
    done = Use(
        "plan_update",
        {
            "operation": "remove",
            "list": "loops",
            "entry_id": str(item["id"]),
            "evidence": f"mail:{SCOPE}",
        },
    )
    await scenario.check(done, NOTHING)
    assert "the person sent a message in this mail thread" in given(scenario.sent[-1])
    assert (await scenario.item())["state"] == "done"

    calls = scenario.model_calls
    await scenario.later(timedelta(days=2))
    assert not await scenario.check()
    assert scenario.model_calls == calls
    assert await scenario.told() == []


async def test_a_pass_cannot_say_that_a_promise_was_kept_without_something_newer(
    scenario: Scenario,
) -> None:
    scenario.mail(SCOPE, "You'll have it soon")
    await scenario.check(_expects(""), NOTHING)
    item = await scenario.item()
    await scenario.chat("Something else entirely", Say("Sure."))
    entry = {"operation": "remove", "list": "loops", "entry_id": str(item["id"])}
    await scenario.check(
        Use("plan_update", entry),
        Use("plan_update", entry | {"evidence": f"mail:{SCOPE}"}),
        # Nor does another list hide it.
        Use("plan_update", entry | {"operation": "change", "list": "ideas", "text": "A scope"}),
        NOTHING,
    )
    assert (await scenario.item())["state"] == "open"


async def test_what_the_person_dismissed_stays_quiet_until_something_new_arrives(
    scenario: Scenario,
) -> None:
    scenario.mail(SCOPE, "You'll have the signed scope tomorrow")
    await scenario.check(_expects("tomorrow"), NOTHING)
    item = await scenario.item()
    await scenario.until_due()
    await scenario.check(READ_MAIL, raises("open_loop", "The scope is late.", str(item["id"])))
    said = await scenario.database.fetchrow(
        "SELECT id,thread_id FROM messages WHERE mark='initiative' ORDER BY created_at DESC LIMIT 1"
    )
    assert said is not None
    dismissed = await scenario.world.client.post(
        f"{scenario.world.prefix}/threads/{said['thread_id']}/messages/{said['id']}/outreach/dismiss",
        json={"stopReminding": True},
    )
    assert dismissed.status_code == 200, dismissed.text
    assert (await scenario.item())["state"] == "dismissed"

    # The same mail read again opens nothing, whatever the model says about it.
    await scenario.chat("Something else entirely", Say("Sure."))
    await scenario.check(
        _expects("tomorrow"), raises("open_loop", "The scope is late.", f"mail:{SCOPE}")
    )
    assert len(await scenario.items()) == 1 and len(await scenario.told()) == 1

    await scenario.later(timedelta(days=1))
    scenario.mail(SCOPE, "So sorry, you'll have the scope tomorrow")
    await scenario.check(_expects("tomorrow"), NOTHING)
    states = [item["state"] for item in await scenario.items()]
    assert states == ["dismissed", "open"]


async def test_an_overdue_matter_comes_with_a_draft_and_nothing_is_sent(scenario: Scenario) -> None:
    scenario.mail(SCOPE, "You'll have the signed scope tomorrow")
    await scenario.check(_expects("tomorrow"), NOTHING)
    await scenario.until_due()
    await scenario.check(
        READ_MAIL,
        Use("send_message", {"threadId": SCOPE, "body": "Hi, is the scope on its way?"}),
    )
    [told] = await scenario.told()
    day = f"{datetime.now(UTC):%A} {datetime.now(UTC).day} {datetime.now(UTC):%B}"
    assert told.startswith(
        f"Still open: The signed scope. It was due {day}. I prepared a reply for you to check."
    )
    assert told.endswith(': "You\'ll have the signed scope tomorrow".')
    assert (await scenario.item())["raised_at"] is not None
    assert await scenario.reasons() == ["looked", "raised_with_draft"]
    assert (("person", "send_message")) not in scenario.sources.server.read


async def test_a_day_with_nothing_to_say_is_silent_and_a_quiet_check_calls_no_model(
    scenario: Scenario,
) -> None:
    scenario.mail("thread-news", "The monthly newsletter")
    assert await scenario.check(NOTHING)
    assert scenario.model_calls == 1
    for _ in range(3):
        await scenario.later(timedelta(hours=6))
        assert not await scenario.check()
    assert scenario.model_calls == 1
    assert await scenario.items() == [] and await scenario.told() == []
