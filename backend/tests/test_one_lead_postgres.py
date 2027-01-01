"""One bot at a time thinks ahead for a person, and the settings and the plan are the person's (#2089)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import connect_test_database
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_initiative_outreach import _candidates, _let_its_time_come, _pass, _say, _spoken
from test_schedules_postgres import _add_person, _app, _seed

from drover import schema
from drover.accounts.credentials import Identity, Tickets
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.memory import memory_routes
from drover.policy import DEFAULT
from drover.schedules.contracts import SetInitiativeLeadRequest
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Initiative, ScheduleProblem
from drover.threads.service import Threads

MIGRATION = "20261225130000_PersonInitiative"
type Crew = tuple[Access, list[UUID]]


def _served(pool: DatabasePool, identity: Identity) -> FastAPI:
    app = _app(pool, identity)
    app.include_router(
        memory_routes(FixedAuthentication(identity, pool), pool, Tickets([Fernet.generate_key()]))
    )
    return app


async def _bot(database: asyncpg.Connection[Any], space: UUID, name: str) -> UUID:
    bot = uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
             model,sandbox_policy,status,depth,created_by_user_id)
           SELECT $1,space_id,$3::text,lower($3::text),'','',model_connection_id,model,'none','active',0,created_by_user_id
           FROM bots WHERE space_id=$2 LIMIT 1""",
        bot,
        space,
        name,
    )
    return bot


@pytest.fixture
async def crew(database: asyncpg.Connection[Any], app_pool: DatabasePool) -> Crew:
    """A person who wrote to three bots, the first of them first."""
    access, first = await _seed(database)
    bots = [first]
    bots += [await _bot(database, access.space_id, name) for name in ("Second", "Third")]
    threads = Threads(app_pool, access.space_id, access.user_id)
    for bot in bots:
        thread = (await threads.create(bot, main=True))["id"]
        await threads.send(UUID(str(thread)), "Hello", True)
    await database.execute("UPDATE runs SET status='completed'")
    await database.execute(
        """UPDATE person_initiative SET introduced_at=now(),
           quiet_hours='{"start":"00:00","end":"00:00","time_zone":"UTC"}'"""
    )
    return access, bots


async def _lead(database: asyncpg.Connection[Any]) -> UUID | None:
    found: UUID | None = await database.fetchval("SELECT lead_bot_id FROM person_initiative")
    return found


async def _due(database: asyncpg.Connection[Any], pool: DatabasePool) -> int:
    await database.execute(
        "UPDATE person_initiative SET next_check_at=now()-interval '1 minute',next_brief_at=NULL"
    )
    return await InitiativeDispatcher(pool).run_due()


async def _write_plan(database: asyncpg.Connection[Any], access: Access, text: str) -> None:
    await database.execute(
        """INSERT INTO person_plans(space_id,audience_user_id,content) VALUES($1,$2,$3::jsonb)
           ON CONFLICT(space_id,audience_user_id) DO UPDATE SET content=excluded.content""",
        access.space_id,
        access.user_id,
        json.dumps({"goals": [_goal(text, "person")], "upcoming": [], "loops": [], "ideas": []}),
    )


# --- who leads ------------------------------------------------------------------------------------


async def test_the_first_bot_written_to_leads_and_later_ones_do_not_enroll(
    crew: Crew, database: asyncpg.Connection[Any]
) -> None:
    _, bots = crew
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 1
    assert await _lead(database) == bots[0]


async def test_three_bots_make_one_pass_for_one_change(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew
    assert await _due(database, app_pool) == 0, "the first check only records what is there"
    # The plan is what all three keep, and the person said it to each of them.
    await _write_plan(database, access, "The scope comes on Friday")
    for bot in bots:
        await _say(database, access.space_id, bot, access.user_id, "The scope comes on Friday.")
    assert await _due(database, app_pool) == 1
    await database.execute("UPDATE person_initiative SET last_pass_at=now()-interval '2 hours'")
    await database.execute("UPDATE runs SET status='completed'")
    assert await _due(database, app_pool) == 0
    passes = await database.fetch("SELECT bot_id FROM runs WHERE trigger='initiative'")
    assert [row["bot_id"] for row in passes] == [bots[0]]


async def test_the_database_refuses_a_second_lead(
    crew: Crew, database: asyncpg.Connection[Any]
) -> None:
    access, bots = crew
    with pytest.raises(asyncpg.UniqueViolationError):
        await database.execute(
            "INSERT INTO person_initiative(space_id,audience_user_id,lead_bot_id) VALUES($1,$2,$3)",
            access.space_id,
            access.user_id,
            bots[1],
        )


async def test_a_move_keeps_the_settings_the_plan_a_pause_and_held_outreach(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew
    later = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    await _pass(
        database,
        app_pool,
        access.space_id,
        bots[0],
        access.user_id,
        _candidates(("prep", "Read the sample budget.", later)),
    )
    await _write_plan(database, access, "Ship the sample")
    await database.execute(
        """UPDATE person_initiative SET level='act',muted_topics='["weather"]',
           daily_budget='{"cost":3}',paused_until=now()+interval '2 hours'"""
    )
    state = """SELECT to_jsonb(i)-'lead_bot_id' settings,(SELECT content FROM person_plans) plan
               FROM person_initiative i"""
    before = await database.fetchrow(state)
    moved = await Initiative(app_pool, DEFAULT).lead(
        access, SetInitiativeLeadRequest(botId=bots[2])
    )
    assert moved is not None and moved.lead is not None
    assert (moved.lead.botId, moved.lead.name) == (bots[2], "Third")
    assert await database.fetchrow(state) == before
    assert await _lead(database) == bots[2]

    await database.execute("UPDATE person_initiative SET paused_until=NULL")
    await _let_its_time_come(database, app_pool)
    (said,) = await _spoken(database)
    assert said["author_bot_id"] == bots[2], "what the last lead held is said by the new one"
    assert "sample budget" in said["parts"]


async def test_two_moves_at_the_same_time_leave_one_lead(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew
    service = Initiative(app_pool, DEFAULT)
    await asyncio.gather(
        *(service.lead(access, SetInitiativeLeadRequest(botId=bot)) for bot in bots[1:] * 4)
    )
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 1
    assert await _lead(database) in bots[1:]


async def test_a_move_during_a_check_keeps_the_last_lead_from_starting_a_pass(
    crew: Crew,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    access, bots = crew
    await _due(database, app_pool)
    await _say(database, access.space_id, bots[0], access.user_id, "Changed.")
    begin = InitiativeDispatcher._begin

    async def moved_after_begin(self: InitiativeDispatcher, *args: Any) -> Any:
        pending = await begin(self, *args)
        await Initiative(app_pool, DEFAULT).lead(access, SetInitiativeLeadRequest(botId=bots[1]))
        return pending

    with monkeypatch.context() as during:
        during.setattr(InitiativeDispatcher, "_begin", moved_after_begin)
        assert await _due(database, app_pool) == 0
    assert await _due(database, app_pool) == 1
    assert (
        await database.fetchval("SELECT bot_id FROM runs WHERE trigger='initiative'") == (bots[1])
    )


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ("status='paused'", "Resume it before you make it your lead"),
        ("initiative_allowed=false", "Initiative is turned off for this bot"),
    ],
)
async def test_a_bot_that_cannot_lead_is_refused_in_words(
    crew: Crew,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    change: str,
    problem: str,
) -> None:
    access, bots = crew
    await database.execute(f"UPDATE bots SET {change} WHERE id=$1", bots[1])  # noqa: S608
    with pytest.raises(ScheduleProblem, match=problem):
        await Initiative(app_pool, DEFAULT).lead(access, SetInitiativeLeadRequest(botId=bots[1]))
    assert await _lead(database) == bots[0]


# --- the lead goes away ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ("status='removed'", "Planner was removed"),
        ("status='paused'", "Planner is paused"),
        ("initiative_allowed=false", "Planner had initiative turned off"),
    ],
)
async def test_a_lead_that_can_no_longer_lead_is_followed_once_with_one_message(
    crew: Crew,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    change: str,
    words: str,
) -> None:
    access, bots = crew
    await _write_plan(database, access, "Ship the sample")
    # The person used the second bot last.
    await database.execute(
        "UPDATE threads SET last_activity_at=now()+interval '1 minute' WHERE bot_id=$1", bots[1]
    )
    await database.execute(f"UPDATE bots SET {change} WHERE id=$1", bots[0])  # noqa: S608
    for _ in range(3):
        await _due(database, app_pool)
        await _let_its_time_come(database, app_pool)
    assert await _lead(database) == bots[1]
    (said,) = await _spoken(database)
    assert said["author_bot_id"] == bots[1]
    text = json.loads(said["parts"])[0]["text"]
    assert text.startswith(words) and "I'm your lead now" in text
    assert "Ship the sample" in str(await database.fetchval("SELECT content FROM person_plans"))


async def test_a_conversation_shared_with_others_does_not_make_its_bot_the_next_lead(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    _, bots = crew
    await database.execute(
        "UPDATE threads SET last_activity_at=now()+interval '1 minute' WHERE bot_id=$1", bots[1]
    )
    await database.execute(
        "UPDATE threads SET audience_user_id=sys.everyone() WHERE bot_id=$1", bots[2]
    )
    await database.execute(
        "UPDATE threads SET last_activity_at=now()+interval '1 hour' WHERE bot_id=$1", bots[2]
    )
    await database.execute("UPDATE bots SET status='paused' WHERE id=$1", bots[0])
    await _due(database, app_pool)
    assert await _lead(database) == bots[1]


async def test_removing_the_last_bot_keeps_the_plan_and_the_next_one_takes_over(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew
    later = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    await _pass(
        database,
        app_pool,
        access.space_id,
        bots[0],
        access.user_id,
        _candidates(("prep", "Read the sample budget.", later)),
    )
    await _write_plan(database, access, "Ship the sample")
    await database.execute("UPDATE person_initiative SET level='act'")
    await database.execute("UPDATE bots SET status='removed'")
    assert await _due(database, app_pool) == 0
    assert await _lead(database) is None
    assert await _spoken(database) == []
    found = await Initiative(app_pool, DEFAULT).get_person(access, "UTC")
    assert found.lead is None and found.level == "act"
    assert [entry.text for entry in found.plan] == ["Ship the sample"]
    assert await _due(database, app_pool) == 0, "nobody is there to think"

    fresh = await _bot(database, access.space_id, "Fresh")
    threads = Threads(app_pool, access.space_id, access.user_id)
    thread = (await threads.create(fresh, main=True))["id"]
    await threads.send(UUID(str(thread)), "Hello", True)
    assert await _lead(database) == fresh
    assert await database.fetchval("SELECT level FROM person_initiative") == "act"

    await _let_its_time_come(database, app_pool)
    (said,) = await _spoken(database)
    assert said["author_bot_id"] == fresh, "what the removed lead held is said by the next one"
    assert await database.fetchval("SELECT bot_id FROM initiative_outreach") == fresh


async def test_a_paused_lead_with_nobody_to_follow_leads_again_when_it_is_back(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew
    await _due(database, app_pool)
    await database.execute("UPDATE bots SET status='paused'")
    await _say(database, access.space_id, bots[0], access.user_id, "Changed.")
    assert await _due(database, app_pool) == 0
    assert await _lead(database) == bots[0]
    await database.execute("UPDATE bots SET status='active' WHERE id=$1", bots[0])
    assert await _due(database, app_pool) == 1
    assert await _spoken(database) == []


# --- over the API ---------------------------------------------------------------------------------


@pytest.fixture
async def clients(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> AsyncIterator[tuple[httpx.AsyncClient, httpx.AsyncClient]]:
    """The person of the crew, and another member of the same space."""
    access, _ = crew
    other = await _add_person(database, access.space_id, "admin")
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=_served(app_pool, Identity(access.user_id, uuid4(), "stamp"))
            ),
            base_url="https://owner.test",
        ) as mine,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_served(app_pool, other)),
            base_url="https://other.test",
        ) as theirs,
    ):
        yield mine, theirs


async def test_every_bots_page_and_the_persons_own_route_answer_the_same_settings(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, bots = crew
    mine, _ = clients
    space = f"/api/spaces/{access.space_id}"
    found = (await mine.get(f"{space}/me/initiative")).json()
    assert found["lead"] == {"botId": str(bots[0]), "name": "Planner"}
    body = {
        "level": "suggest",
        "sources": ["notes"],
        "quietHours": {"start": "22:00", "end": "06:00", "timeZone": "Asia/Kolkata"},
        "briefTime": "08:30",
        "dailyBudget": {},
        "actAfterUntrusted": "ask",
        "mutedTopics": ["weather"],
        "kinds": {},
        "dreamApply": "review",
    }
    body["kinds"] = {"morningOnly": True, "morningBrief": False}
    assert (await mine.put(f"{space}/me/initiative", json=body)).status_code == 400
    body["kinds"] = {"morningOnly": True, "morningBrief": True}
    saved = await mine.put(f"{space}/me/initiative", json=body)
    assert saved.json()["kinds"]["morningOnly"] is True
    assert saved.status_code == 200, saved.text
    for bot in bots:
        seen = (await mine.get(f"{space}/bots/{bot}/initiative")).json()
        assert seen == {
            key: value for key, value in saved.json().items() if key not in {"lead", "watched"}
        }
    paused = await mine.put(f"{space}/me/initiative/pause", json={"paused": True})
    assert paused.json()["pausedUntil"] is not None
    # An installed app saves on one bot's page. The role stays where it is.
    again = await mine.put(f"{space}/bots/{bots[2]}/initiative", json=body | {"level": "draft"})
    assert again.status_code == 200, again.text
    found = (await mine.get(f"{space}/me/initiative")).json()
    assert (found["level"], found["lead"]["botId"]) == ("draft", str(bots[0]))


async def test_another_member_reads_and_sets_only_their_own(
    crew: Crew,
    clients: tuple[httpx.AsyncClient, httpx.AsyncClient],
    database: asyncpg.Connection[Any],
) -> None:
    access, bots = crew
    mine, theirs = clients
    space = f"/api/spaces/{access.space_id}"
    await _write_plan(database, access, "A private goal")
    await database.execute("UPDATE person_initiative SET level='act'")
    before = await database.fetchrow("SELECT * FROM person_initiative")

    seen = await theirs.get(f"{space}/me/initiative")
    assert seen.json()["lead"] is None and seen.json()["level"] == "draft"
    assert seen.json()["plan"] == [] and "A private goal" not in seen.text
    assert (await theirs.get(f"{space}/me/plan")).json() == []
    moved = await theirs.put(f"{space}/me/initiative/lead", json={"botId": str(bots[1])})
    assert moved.json()["lead"]["botId"] == str(bots[1])
    assert (
        await theirs.put(f"{space}/me/initiative/pause", json={"paused": True})
    ).status_code == 200
    kept = await database.fetchrow(
        "SELECT * FROM person_initiative WHERE audience_user_id=$1", access.user_id
    )
    assert kept == before
    assert (await mine.get(f"{space}/me/initiative")).json()["lead"]["botId"] == str(bots[0])


async def test_a_bot_that_is_not_in_the_space_is_not_found(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, _ = crew
    answer = await clients[0].put(
        f"/api/spaces/{access.space_id}/me/initiative/lead", json={"botId": str(uuid4())}
    )
    assert answer.status_code == 404


async def test_a_bot_is_kept_private_for_the_person_who_asked(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, bots = crew
    mine, theirs = clients
    space = f"/api/spaces/{access.space_id}/bots"
    keep = {"private": True, "removeShared": False}
    assert (await mine.put(f"{space}/{bots[1]}/memory/private", json=keep)).status_code == 204
    assert (await mine.get(f"{space}/{bots[1]}/memory")).json()["keptPrivate"] is True
    assert (await theirs.get(f"{space}/{bots[1]}/memory")).json()["keptPrivate"] is False
    lead = await mine.put(f"{space}/{bots[0]}/memory/private", json=keep)
    assert lead.status_code == 409
    assert lead.json()["title"] == "This is your lead bot. Make another bot your lead first."
    assert (await mine.get(f"{space}/{bots[0]}/memory")).json()["keptPrivate"] is False
    assert (await mine.put(f"{space}/{uuid4()}/memory/private", json=keep)).status_code == 404


async def test_the_plan_is_one_whichever_way_it_is_asked_for(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, bots = crew
    mine, theirs = clients
    space = f"/api/spaces/{access.space_id}"
    added = await mine.post(f"{space}/me/plan", json={"list": "goals", "text": "Ship it"})
    assert added.status_code == 201, added.text
    entry = added.json()["id"]
    for bot in bots:
        assert [row["id"] for row in (await mine.get(f"{space}/bots/{bot}/plan")).json()] == [entry]
    body = {"list": "goals", "text": "Ship it today"}
    assert (await theirs.put(f"{space}/me/plan/{entry}", json=body)).status_code == 404
    assert (await theirs.delete(f"{space}/me/plan/{entry}")).status_code == 404
    changed = await mine.put(f"{space}/me/plan/{entry}", json=body)
    assert changed.json()["text"] == "Ship it today"
    assert (await mine.delete(f"{space}/me/plan/{entry}")).status_code == 204
    assert (await mine.get(f"{space}/bots/{bots[1]}/plan")).json() == []


async def test_a_plan_entry_is_due_on_a_date_somebody_means(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, _ = crew
    mine, _ = clients
    plan = f"/api/spaces/{access.space_id}/me/plan"
    body = {"list": "goals", "text": "Ship it"}
    kept = await mine.post(plan, json=body | {"due": "2027-01-08T09:00:00Z"})
    assert kept.status_code == 201, kept.text
    for due in ("0001-01-01T00:00:00Z", "1969-12-31T23:00:00Z", "9999-12-31T23:59:59Z"):
        wrong = body | {"due": due}
        for refused in (
            await mine.post(plan, json=wrong),
            await mine.put(f"{plan}/{kept.json()['id']}", json=wrong),
        ):
            assert refused.status_code == 400, due
            assert "Choose a due date from 1970 to 9998, or leave it empty." in refused.text
    assert (await mine.get(plan)).json() == [kept.json()]


# --- the claim functions --------------------------------------------------------------------------


async def test_the_claims_name_the_lead_once_and_pass_over_a_free_role(
    crew: Crew, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bots = crew

    async def claim(name: str) -> list[tuple[UUID, UUID]]:
        await database.execute(
            """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',
               next_outreach_at=now()-interval '1 minute'"""
        )
        now = datetime.now(UTC)
        async with TenantScope(app_pool.raw_pool, TenantContext()).begin() as work:
            found = [
                row
                for _ in range(2)
                for row in await work.connection.fetch(
                    f"SELECT * FROM sys.{name}($1,$2,10)",  # noqa: S608
                    now,
                    now + timedelta(minutes=5),
                )
            ]
            await work.commit()
        return [(row["bot_id"], row["audience_user_id"]) for row in found]

    for name in ("claim_due_initiative", "claim_due_outreach"):
        assert await claim(name) == [(bots[0], access.user_id)]
    await database.execute("UPDATE person_initiative SET lead_bot_id=NULL")
    for name in ("claim_due_initiative", "claim_due_outreach"):
        assert await claim(name) == []


# --- the upgrade ----------------------------------------------------------------------------------


@pytest.fixture
async def before_upgrade(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncpg.Connection[Any]]:
    """A database as it was before a person had one lead."""
    async with database_before(monkeypatch, MIGRATION) as connection:
        yield connection


@asynccontextmanager
async def database_before(
    monkeypatch: pytest.MonkeyPatch, migration: str
) -> AsyncIterator[asyncpg.Connection[Any]]:
    """A database with every migration before the one named."""
    name = "drover_py_lead_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        connection = await connect_test_database(name)
        try:
            await schema.configure_database(connection)
            with monkeypatch.context() as earlier:
                cutoff = schema.PYTHON_MIGRATIONS.index(migration)
                earlier.setattr(schema, "_PYTHON_STEPS", schema._PYTHON_STEPS[:cutoff])
                await _migrate(connection)
            yield connection
        finally:
            await connection.close()
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


async def _migrate(database: asyncpg.Connection[Any]) -> None:
    await database.execute("SET ROLE drover_owner")
    await schema.migrate(database)
    await database.execute("RESET ROLE")


async def _old_row(
    database: asyncpg.Connection[Any],
    access: Access,
    bot: UUID,
    *,
    level: str,
    used: timedelta,
    plan: list[dict[str, Any]],
    **columns: Any,
) -> None:
    await database.execute(
        """INSERT INTO bot_initiative(space_id,bot_id,audience_user_id,level,muted_topics,paused_until,
           next_outreach_at) VALUES($1,$2,$3,$4,$5::jsonb,$6,$7)""",
        access.space_id,
        bot,
        access.user_id,
        level,
        json.dumps(columns.get("muted", [])),
        columns.get("paused_until"),
        columns.get("next_outreach_at"),
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now()-$5::interval)""",
        uuid4(),
        access.space_id,
        access.user_id,
        bot,
        used,
    )
    await database.execute(
        """INSERT INTO bot_plans(space_id,bot_id,audience_user_id,content)
           VALUES($1,$2,$3,$4::jsonb)""",
        access.space_id,
        bot,
        access.user_id,
        json.dumps({"goals": plan, "upcoming": [], "loops": [], "ideas": []}),
    )


def _goal(text: str, source: str) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "text": text,
        "due": None,
        "source": source,
        "source_ref": None,
        "tainted": False,
        "updated_at": "2026-12-01T00:00:00+00:00",
    }


async def _hold(database: asyncpg.Connection[Any], access: Access, bot: UUID, text: str) -> None:
    await database.execute(
        """INSERT INTO initiative_outreach(id,space_id,bot_id,audience_user_id,kind,text,fingerprint,
           state,send_at) VALUES($1,$2,$3,$4,'idea',$5,$5,'held',now()+interval '1 hour')""",
        uuid4(),
        access.space_id,
        bot,
        access.user_id,
        text,
    )


async def test_the_upgrade_takes_the_bot_used_last_and_keeps_every_entry_and_the_pause(
    before_upgrade: asyncpg.Connection[Any],
) -> None:
    database = before_upgrade
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    third = await _bot(database, access.space_id, "Third")
    paused = datetime(2030, 1, 2, tzinfo=UTC)
    soon = datetime(2030, 1, 1, tzinfo=UTC)
    # More than one plan may hold today: nothing is dropped for that.
    many = [_goal(f"Goal {number}", "person") for number in range(60)]
    await _old_row(database, access, first, level="off", used=timedelta(0), plan=many, muted=["a"])
    await _old_row(
        database,
        access,
        second,
        level="act",
        used=timedelta(hours=1),
        plan=[_goal("From chat", "conversation")],
        muted=["Weather"],
        paused_until=paused,
    )
    await _old_row(
        database,
        access,
        third,
        level="draft",
        used=timedelta(hours=2),
        plan=[_goal("Mine", "person")],
        muted=["weather", "news"],
        next_outreach_at=soon,
    )
    await _hold(database, access, first, "From a bot that was turned off")
    await _hold(database, access, third, "From a bot that was on")

    await _migrate(database)
    row = await database.fetchrow("SELECT * FROM person_initiative")
    assert row is not None
    assert (row["lead_bot_id"], row["level"], row["paused_until"]) == (second, "act", paused)
    assert row["next_outreach_at"] == soon
    assert {topic.lower() for topic in json.loads(row["muted_topics"])} == {"a", "news", "weather"}
    content = json.loads(await database.fetchval("SELECT content::text FROM person_plans"))
    assert len(content["goals"]) == 62
    named = {entry["text"]: entry.get("bot_id") for entry in content["goals"]}
    assert named["From chat"] == str(second) and named["Mine"] is None
    held = await database.fetch("SELECT bot_id,text FROM initiative_outreach")
    assert [(item["bot_id"], item["text"]) for item in held] == [(second, "From a bot that was on")]
    assert await database.fetchval("SELECT to_regclass('bot_initiative')") is None
    assert await database.fetchval("SELECT to_regclass('bot_plans')") is None
    forced = await database.fetch(
        """SELECT relname FROM pg_class WHERE relforcerowsecurity
           AND relname IN ('bots','threads','initiative_outreach','person_initiative','person_plans')"""
    )
    assert len(forced) == 5


async def test_the_upgrade_leaves_a_person_whose_every_bot_is_off_off(
    before_upgrade: asyncpg.Connection[Any],
) -> None:
    database = before_upgrade
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await _old_row(database, access, first, level="off", used=timedelta(hours=1), plan=[])
    await _old_row(database, access, second, level="off", used=timedelta(0), plan=[])
    await _migrate(database)
    rows = await database.fetch("SELECT lead_bot_id,level FROM person_initiative")
    assert [(row["lead_bot_id"], row["level"]) for row in rows] == [(second, "off")]


async def test_the_upgrade_keeps_a_plan_whose_bot_has_no_settings(
    before_upgrade: asyncpg.Connection[Any],
) -> None:
    database = before_upgrade
    access, first = await _seed(database)
    await _old_row(
        database, access, first, level="draft", used=timedelta(0), plan=[_goal("A", "x")]
    )
    await database.execute("DELETE FROM bot_initiative")
    await _migrate(database)
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 0
    assert "A" in await database.fetchval("SELECT content->'goals'->0->>'text' FROM person_plans")


async def test_personal_loop_completion_is_private_and_shared_across_bot_views(
    crew: Crew, clients: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    access, bots = crew
    mine, other = clients
    space = f"/api/spaces/{access.space_id}"
    plan = f"{space}/me/plan"
    first = await mine.post(plan, json={"list": "loops", "text": "Check the revised estimate"})
    assert first.status_code == 201, first.text
    entry = first.json()["id"]
    path = f"{plan}/{entry}/done"
    assert (await other.post(path)).status_code == 404
    for bot in bots:
        view = f"{space}/bots/{bot}/plan"
        assert [row["id"] for row in (await mine.get(view)).json()] == [entry]
        assert (await other.get(view)).json() == []
    assert (await mine.post(path)).status_code == 204
    assert (await mine.post(path)).status_code == 404
    for bot in bots:
        assert (await mine.get(f"{space}/bots/{bot}/plan")).json() == []
