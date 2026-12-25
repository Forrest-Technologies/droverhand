"""Initiative settings survive a save and a later read through the database."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest
from test_schedules_postgres import _app, _seed, _time_body

from drover.accounts.credentials import Identity
from drover.data import DatabasePool
from drover.memory.service import Access as MemoryAccess
from drover.memory.service import MemoryPlans, PlanList
from drover.policy import DEFAULT
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Schedules

type Seeded = tuple[httpx.AsyncClient, str, Access, UUID]


@pytest.fixture
async def seeded(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> AsyncIterator[Seeded]:
    access, bot_id = await _seed(database)
    app = _app(app_pool, Identity(access.user_id, uuid4(), "stamp"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://owner.test"
    ) as client:
        yield client, f"/api/spaces/{access.space_id}/bots/{bot_id}/initiative", access, bot_id


def _settings(budget: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "level": "draft",
        "sources": ["conversations"],
        "quietHours": {"start": "22:00", "end": "06:00", "timeZone": "Asia/Kolkata"},
        "briefTime": "08:30",
        "dailyBudget": budget or {},
        "actAfterUntrusted": "ask",
        "mutedTopics": [],
        "kinds": {},
        "dreamApply": "review",
    }


async def _stored_cost(database: asyncpg.Connection[Any]) -> tuple[str, str | None]:
    row = await database.fetchrow(
        """SELECT jsonb_typeof(daily_budget->'cost') kind,daily_budget->>'cost' cost
           FROM person_initiative"""
    )
    assert row is not None
    return row["kind"], row["cost"]


async def test_stored_plan_entries_are_returned_with_the_settings(
    seeded: Seeded, app_pool: DatabasePool
) -> None:
    client, url, access, bot_id = seeded
    plans = MemoryPlans(app_pool)
    person = MemoryAccess(access.space_id, access.user_id)
    due = datetime(2030, 1, 2, 3, 4, tzinfo=UTC)
    lists: tuple[PlanList, ...] = ("goals", "upcoming", "loops", "ideas")
    for name in lists:
        added = await plans.add_plan(
            person, bot_id, name, f"One of the {name}", due if name == "upcoming" else None
        )
        assert added is not None

    for response in (
        await client.get(url),
        await client.put(url, json=_settings()),
        await client.put(f"{url}/pause", json={"paused": True, "timeZone": "UTC"}),
    ):
        assert response.status_code == 200, response.text
        found = response.json()["plan"]
        assert [entry["list"] for entry in found] == list(lists)
        assert [entry["sourceRef"] for entry in found] == [None] * 4
        assert found[1]["due"].startswith("2030-01-02T03:04:00")

    expected = await plans.list_plan(person, bot_id)
    assert expected is not None
    assert [entry["id"] for entry in found] == [str(entry.id) for entry in expected]


@pytest.mark.parametrize(
    ("sent", "stored", "answered"),
    [
        (0.1, "0.1", 0.1),
        (5, "5", 5.0),
        (2.675, "2.675", 2.675),
        (1e-7, "0.0000001", 1e-7),
        ("12.34", "12.34", 12.34),
        # The contract's string form keeps every digit; the JSON number answered is a double.
        ("0.1000000000000000000001", "0.1000000000000000000001", 0.1),
    ],
)
async def test_daily_cost_budget_is_saved_exactly(
    seeded: Seeded,
    database: asyncpg.Connection[Any],
    sent: object,
    stored: str,
    answered: float,
) -> None:
    client, url, _, _ = seeded
    saved = await client.put(url, json=_settings({"cost": sent}))
    assert saved.status_code == 200, saved.text
    reread = await client.get(url)
    for response in (saved, reread):
        assert response.json()["dailyBudget"] == {"cost": answered, "tokens": None}
    assert await _stored_cost(database) == ("number", stored)

    # What a client read can be saved again, as it is when another setting changes.
    again = await client.put(url, json=_settings(reread.json()["dailyBudget"]))
    assert again.status_code == 200, again.text
    assert again.json()["dailyBudget"] == {"cost": answered, "tokens": None}


@pytest.mark.parametrize(
    "cost",
    ["true", "0", "-1.5", "NaN", "Infinity", "1e999", '""', '"abc"', '"NaN"', '"1e3"', '" 1"'],
)
async def test_daily_cost_budget_rejects_what_is_not_a_positive_amount(
    seeded: Seeded, database: asyncpg.Connection[Any], cost: str
) -> None:
    client, url, _, _ = seeded
    body = json.dumps(_settings({"cost": "COST"})).replace('"COST"', cost)
    refused = await client.put(url, content=body, headers={"content-type": "application/json"})
    assert refused.status_code == 400, refused.text
    assert not await database.fetchval("SELECT count(*) FROM person_initiative")


@pytest.mark.parametrize(
    ("budget", "stop"),
    [("0.3000000000000000000001", None), ("0.3", "limit")],
)
async def test_cost_budget_is_compared_with_spend_exactly(
    seeded: Seeded,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    budget: str,
    stop: str | None,
) -> None:
    client, url, access, bot_id = seeded
    saved = await client.put(url, json=_settings({"cost": budget}))
    assert saved.status_code == 200, saved.text
    schedules = Schedules(app_pool, DEFAULT)
    schedule = await schedules.create(access, bot_id, _time_body())
    assert schedule is not None
    queued = await schedules.run_once(access, bot_id, schedule.id)
    assert queued is not None and queued[1] is not None
    await database.execute(
        """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,
           model,input_tokens,output_tokens,cached_tokens,cost,currency)
           SELECT $1,$2,$3,$3,$4,id,'test',1,1,0,0.3,'USD' FROM model_connections
           WHERE space_id=$2""",
        uuid4(),
        access.space_id,
        queued[1],
        bot_id,
    )
    dispatcher = InitiativeDispatcher(app_pool)
    await database.execute("UPDATE runs SET trigger='initiative' WHERE id=$1", queued[1])
    found = await dispatcher.stop_before_inference(access.space_id, bot_id, access.user_id)
    assert found == stop


def _assert_midnight(paused_until: str, zone: str) -> None:
    moment = datetime.fromisoformat(paused_until)
    local = moment.astimezone(ZoneInfo(zone))
    assert local.time() == time.min
    assert timedelta() < moment - datetime.now(UTC) <= timedelta(hours=25)


async def test_first_pause_keeps_the_device_zone_for_quiet_hours(
    seeded: Seeded, database: asyncpg.Connection[Any]
) -> None:
    client, url, _, _ = seeded
    paused = await client.put(f"{url}/pause", json={"paused": True, "timeZone": "Asia/Kolkata"})
    assert paused.status_code == 200, paused.text
    quiet = {"start": "21:00", "end": "07:00", "timeZone": "Asia/Kolkata"}
    assert paused.json()["nextCheckAt"] is not None
    assert paused.json()["quietHours"] == quiet
    _assert_midnight(paused.json()["pausedUntil"], "Asia/Kolkata")

    reread = await client.get(url, params={"zone": "UTC"})
    assert reread.json()["quietHours"] == quiet

    resumed = await client.put(f"{url}/pause", json={"paused": False, "timeZone": "UTC"})
    assert resumed.json()["nextCheckAt"] == paused.json()["nextCheckAt"]
    assert resumed.json()["pausedUntil"] is None
    assert resumed.json()["quietHours"] == quiet


async def test_pause_before_any_save_ends_at_the_device_midnight(
    seeded: Seeded, database: asyncpg.Connection[Any]
) -> None:
    client, url, access, bot_id = seeded
    # The row a first conversation enrolls: every default, so UTC that nobody chose.
    await database.execute(
        """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,next_check_at)
           VALUES($1,$2,$3,now())""",
        access.space_id,
        bot_id,
        access.user_id,
    )
    paused = await client.put(f"{url}/pause", json={"paused": True, "timeZone": "Asia/Kolkata"})
    assert paused.status_code == 200, paused.text
    _assert_midnight(paused.json()["pausedUntil"], "Asia/Kolkata")
    # Nobody chose UTC, so the device's zone is kept from here on, with the first brief in it.
    assert paused.json()["quietHours"]["timeZone"] == "Asia/Kolkata"
    assert paused.json()["nextBriefAt"] is not None


async def test_pause_after_a_save_keeps_the_saved_zone(seeded: Seeded) -> None:
    client, url, _, _ = seeded
    body = _settings()
    body["quietHours"] = {"start": "22:00", "end": "06:00", "timeZone": "UTC"}
    assert (await client.put(url, json=body)).status_code == 200
    paused = await client.put(f"{url}/pause", json={"paused": True, "timeZone": "Asia/Kolkata"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["quietHours"] == body["quietHours"]
    _assert_midnight(paused.json()["pausedUntil"], "UTC")


async def test_settings_of_another_person_stay_untouched_by_a_first_pause(
    seeded: Seeded, database: asyncpg.Connection[Any]
) -> None:
    client, url, access, bot_id = seeded
    other = uuid4()
    await database.execute(
        """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level)
           VALUES($1,$2,$3,'act')""",
        access.space_id,
        bot_id,
        other,
    )
    paused = await client.put(f"{url}/pause", json={"paused": True, "timeZone": "Asia/Kolkata"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["level"] == "draft"
    theirs = await database.fetchrow(
        """SELECT paused_until,quiet_hours->>'time_zone' zone FROM person_initiative
           WHERE audience_user_id=$1""",
        other,
    )
    assert theirs is not None
    assert (theirs["paused_until"], theirs["zone"]) == (None, "UTC")
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 2


@pytest.mark.parametrize("tokens", [42, "42", "9223372036854775807"])
async def test_token_budget_round_trip(seeded: Seeded, tokens: int | str) -> None:
    client, url, _, _ = seeded
    saved = await client.put(url, json=_settings({"tokens": tokens}))
    assert saved.status_code == 200, saved.text
    assert (await client.get(url)).json()["dailyBudget"] == {"tokens": int(tokens), "cost": None}


@pytest.mark.parametrize("tokens", [True, 1.5, "01", "1e2", "0", "-1", "9223372036854775808"])
async def test_invalid_token_budget_is_refused(seeded: Seeded, tokens: object) -> None:
    client, url, _, _ = seeded
    assert (await client.put(url, json=_settings({"tokens": tokens}))).status_code == 400


@pytest.mark.parametrize("level", ["off", "draft"])
async def test_resume_repairs_only_enabled_unscheduled_rows(
    seeded: Seeded, database: asyncpg.Connection[Any], level: str
) -> None:
    client, url, access, bot_id = seeded
    await database.execute(
        """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,paused_until)
           VALUES($1,$2,$3,$4,now())""",
        access.space_id,
        bot_id,
        access.user_id,
        level,
    )
    resumed = await client.put(f"{url}/pause", json={"paused": False, "timeZone": "UTC"})
    assert resumed.status_code == 200
    assert (resumed.json()["nextCheckAt"] is not None) == (level != "off")
