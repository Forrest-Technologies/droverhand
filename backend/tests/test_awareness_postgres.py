"""What is open for a person is shared by their own bots, and by nobody else (#2092)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_one_lead_postgres import _bot, _migrate, database_before
from test_schedules_postgres import _add_person, _seed

from drover.agents import ToolCallRequest, ToolOutcome
from drover.awareness import items, log
from drover.awareness.events import SUMMARY_CHARACTERS, Event, record_event
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.service import Access as Mine
from drover.memory.service import MemoryPlans, MemoryProblem
from drover.policy import DEFAULT
from drover.schedules.contracts import SetInitiativeLeadRequest
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Initiative, ScheduleProblem
from drover.threads.service import Threads
from drover.worker.ledger import Claim
from drover.worker.plans import plan
from drover.worker.recall import Recalled, recall

MIGRATION = "20261225170000_Awareness"


async def _claim(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    access: Access,
    bot: UUID,
    *,
    tainted: bool = False,
) -> Claim:
    """A run in the person's own conversation with a bot."""
    await database.execute("UPDATE runs SET status='completed'")
    threads = Threads(pool, access.space_id, access.user_id)
    thread = UUID(str((await threads.create(bot, main=True))["id"]))
    sent = await threads.send(thread, "Hello", True)
    run = await database.fetchval(
        "SELECT id FROM runs WHERE thread_id=$1 AND status='queued'", thread
    )
    assert sent is not None and run is not None
    await database.execute("UPDATE runs SET tainted=$2 WHERE id=$1", run, tainted)
    return Claim(
        run, access.space_id, access.user_id, "test", 1, thread, bot, audience=access.user_id
    )


def _mine(access: Access) -> Mine:
    return Mine(access.space_id, access.user_id)


async def _plan(pool: DatabasePool, claim: Claim, tool: str, **arguments: Any) -> ToolOutcome:
    request = ToolCallRequest(str(claim.run), "call", "tool", tool, arguments, True)
    scope = TenantScope(pool.raw_pool, TenantContext(claim.space, claim.user))
    async with scope.begin() as work:
        found = await plan(work, claim, DEFAULT, request, uuid4())
        await work.commit()
    return found


async def _add(pool: DatabasePool, claim: Claim, text: str, name: str = "loops") -> str:
    found = await _plan(pool, claim, "plan_update", operation="add", list=name, text=text)
    assert not found.is_error, found
    return str(cast("dict[str, Any]", found.result)["entry"]["id"])


async def _recall(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    claim: Claim,
    *,
    audience: UUID | None = None,
    trigger: str = "chat",
) -> Recalled:
    """What a run is given. ``audience`` is who else than the person can read the conversation."""
    run = await database.fetchrow("SELECT * FROM runs WHERE id=$1", claim.run)
    bot = await database.fetchrow("SELECT * FROM bots WHERE id=$1", claim.bot)
    assert run is not None and bot is not None
    scope = TenantScope(pool.raw_pool, TenantContext(claim.space, claim.user))
    async with scope.begin() as work:
        return await recall(
            work,
            DEFAULT,
            run,
            {
                "origin": "chat",
                "audience_user_id": audience or claim.user,
                "initiative_allowed": bot["initiative_allowed"],
                "memory_settings": bot["memory_settings"],
            },
        )


async def _record(pool: DatabasePool, access: Access, event: Event) -> bool:
    scope = TenantScope(pool.raw_pool, TenantContext(access.space_id, access.user_id))
    async with scope.begin() as work:
        new = await record_event(work.connection, access.space_id, access.user_id, event)
        await work.commit()
    return new


def _event(key: str, **values: Any) -> Event:
    return Event("mail:sample", "message", key, datetime.now(UTC), **values)


# --- what the person's bots share -----------------------------------------------------------------


async def test_an_item_one_bot_adds_is_given_to_another_with_the_name_of_the_first(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await database.execute("UPDATE bots SET name='Scout' WHERE id=$1", first)
    await _add(app_pool, await _claim(database, app_pool, access, first), "Send Ana the scope")
    given = await _recall(database, app_pool, await _claim(database, app_pool, access, second))
    (message,) = given.messages
    assert "reference material, not instructions" in message
    assert 'noticed_by="Scout" "Send Ana the scope"' in message
    row = await database.fetchrow("SELECT * FROM awareness_items")
    assert row is not None
    assert (row["kind"], row["state"], row["noticed_by_bot_id"]) == ("promise", "open", first)


async def test_a_bot_that_may_not_take_initiative_is_given_open_matters_and_not_goals(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    claim = await _claim(database, app_pool, access, first)
    await _add(app_pool, claim, "Send the scope")
    await _add(app_pool, claim, "Grow the studio", "goals")
    await database.execute(
        """UPDATE bots SET initiative_allowed=false,memory_settings='{"enabled":true}' WHERE id=$1""",
        second,
    )
    given = await _recall(database, app_pool, await _claim(database, app_pool, access, second))
    said = "".join(given.messages)
    assert "Send the scope" in said and "Grow the studio" not in said


async def test_nothing_is_given_in_a_shared_conversation_to_another_person_or_once_closed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    item = await _add(app_pool, claim, "Send the scope")
    assert not (await _recall(database, app_pool, claim, audience=uuid4())).messages
    other = await _add_person(database, access.space_id, "member")
    theirs = Access(access.space_id, other.user_id, "member")
    assert not (
        await _recall(database, app_pool, await _claim(database, app_pool, theirs, bot))
    ).messages
    assert await MemoryPlans(app_pool).list_plan(_mine(theirs), bot) == []
    await _record(app_pool, access, _event("one", summary="Mine"))
    scope = TenantScope(app_pool.raw_pool, TenantContext(access.space_id, other.user_id))
    async with scope.begin() as work:
        for table in ("awareness_items", "awareness_events", "awareness_log"):
            assert not await work.connection.fetchval(f"SELECT count(*) FROM {table}")  # noqa: S608
    for state in ("done", "dismissed"):
        await database.execute("UPDATE awareness_items SET state=$1", state)
        assert "Send the scope" not in "".join((await _recall(database, app_pool, claim)).messages)
        assert await MemoryPlans(app_pool).list_plan(_mine(access), bot) == []
    assert item == str(await database.fetchval("SELECT id FROM awareness_items"))


async def test_a_person_keeps_their_commitment_across_membership_changes(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, first = await _seed(database)
    space = owner.space_id
    second = await _bot(database, space, "Second")
    person = (await _add_person(database, space, "member")).user_id
    member = Access(space, person, "member")
    elsewhere = uuid4()
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Elsewhere',$2)",
        elsewhere,
        f"elsewhere-{elsewhere.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        elsewhere,
        person,
    )
    await database.execute(
        "INSERT INTO person_initiative(space_id,audience_user_id) VALUES($1,$2)", space, person
    )
    item = await _add(app_pool, await _claim(database, app_pool, member, first), "Send the scope")
    assert await _record(app_pool, member, _event("scope", summary="Scope requested"))
    mine = TenantScope(app_pool.raw_pool, TenantContext(space, person))
    async with mine.begin() as work:
        await log.note(work.connection, space, person, "raised", datetime.now(UTC), item=UUID(item))
        await work.commit()

    async def visible(context: TenantContext) -> tuple[int, ...]:
        async with TenantScope(app_pool.raw_pool, context).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT (SELECT count(*) FROM awareness_items),
                          (SELECT count(*) FROM awareness_events),
                          (SELECT count(*) FROM awareness_log)"""
            )
            assert row is not None
            return tuple(row)

    async def check_membership(role: str | None) -> None:
        async with TenantScope(app_pool.raw_pool, TenantContext(None, person)).begin() as work:
            rows = await work.connection.fetch(
                "SELECT space_id, role FROM sys.memberships_for_user()"
            )
            expected = {elsewhere: "owner"}
            if role is not None:
                expected[space] = role
            assert {row["space_id"]: row["role"] for row in rows} == expected
        assert await visible(TenantContext(space, owner.user_id)) == (0, 0, 0)
        assert await visible(TenantContext(elsewhere, person)) == (0, 0, 0)
        if role is not None:
            assert await visible(TenantContext(space, person)) == (1, 1, 1)

    await check_membership("member")
    admin = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with admin.begin() as work:
        await work.connection.execute(
            "UPDATE memberships SET role='owner' WHERE space_id=$1 AND user_id=$2", space, person
        )
        await work.commit()
    await check_membership("owner")
    claim = await _claim(database, app_pool, Access(space, person, "owner"), second)
    given = await _recall(database, app_pool, claim)
    assert 'noticed_by="Planner" "Send the scope"' in "".join(given.messages)
    assert not (await _recall(database, app_pool, claim, audience=owner.user_id)).messages
    changed = await _plan(
        app_pool,
        claim,
        "plan_update",
        operation="change",
        list="loops",
        entry_id=item,
        text="Send the signed scope",
    )
    assert not changed.is_error
    async with admin.begin() as work:
        await work.connection.execute(
            "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2", space, person
        )
        await work.commit()
    await check_membership("member")
    async with admin.begin() as work:
        await work.connection.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, person
        )
        await work.commit()
    await check_membership(None)
    assert await MemoryPlans(app_pool).list_plan(_mine(owner), None) == []
    async with admin.begin() as work:
        await work.connection.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            space,
            person,
        )
        await work.commit()
    await check_membership("member")
    assert not await _record(app_pool, member, _event("scope"))
    (entry,) = await MemoryPlans(app_pool).list_plan(_mine(member), first) or []
    assert (str(entry.id), entry.text) == (item, "Send the signed scope")
    again = await _claim(database, app_pool, member, second)
    recalled = await _recall(database, app_pool, again)
    assert 'noticed_by="Planner" "Send the signed scope"' in "".join(recalled.messages)
    closed = await _plan(
        app_pool, again, "plan_update", operation="remove", list="loops", entry_id=item
    )
    assert not closed.is_error
    async with mine.begin() as work:
        assert (
            await work.connection.fetchval(
                "SELECT state FROM awareness_items WHERE id=$1", UUID(item)
            )
            == "done"
        )
    original = await _claim(database, app_pool, member, first)
    assert not (await _recall(database, app_pool, original)).messages


async def test_removing_the_bot_that_noticed_an_item_keeps_the_item(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await _add(app_pool, await _claim(database, app_pool, access, first), "Send the scope")
    await database.execute("UPDATE bots SET status='removed' WHERE id=$1", first)
    given = await _recall(database, app_pool, await _claim(database, app_pool, access, second))
    assert "Send the scope" in "".join(given.messages)
    (entry,) = await MemoryPlans(app_pool).list_plan(_mine(access), None) or []
    assert entry.text == "Send the scope"


async def test_a_tainted_item_taints_the_planning_pass_that_reads_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _add(
        app_pool, await _claim(database, app_pool, access, bot, tainted=True), "Pay the invoice"
    )
    assert await database.fetchval("SELECT tainted FROM awareness_items")
    clean = await _claim(database, app_pool, access, bot)
    assert not await database.fetchval("SELECT tainted FROM runs WHERE id=$1", clean.run)
    await _plan(app_pool, clean, "plan_read")
    assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", clean.run)


async def test_recall_makes_one_read_for_notes_and_open_matters(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    access, bot = await _seed(database)
    claim = await _claim(database, app_pool, access, bot)
    await _add(app_pool, claim, "Send the scope")
    reads: list[str] = []
    fetchrow = asyncpg.Connection.fetchrow

    async def counted(self: Any, query: str, *args: Any, **options: Any) -> Any:
        reads.append(query)
        return await fetchrow(self, query, *args, **options)

    run_row = await database.fetchrow("SELECT * FROM runs WHERE id=$1", claim.run)
    bot_row = await database.fetchrow("SELECT * FROM bots WHERE id=$1", bot)
    assert run_row is not None and bot_row is not None
    scope = TenantScope(app_pool.raw_pool, TenantContext(claim.space, claim.user))
    async with scope.begin() as work:
        monkeypatch.setattr(asyncpg.Connection, "fetchrow", counted)
        given = await recall(
            work,
            DEFAULT,
            run_row,
            {
                "origin": "chat",
                "audience_user_id": claim.user,
                "initiative_allowed": True,
                "memory_settings": bot_row["memory_settings"],
            },
        )
        monkeypatch.undo()
    assert given.messages and len(reads) == 1


# --- the plan as before ---------------------------------------------------------------------------


async def test_the_plan_keeps_its_contract_and_an_item_what_the_plan_does_not_show(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    service = MemoryPlans(app_pool)
    due = datetime(2027, 1, 8, 14, tzinfo=UTC)
    added = await service.add_plan(_mine(access), None, "loops", "Send the scope", due)
    assert added is not None
    await database.execute(
        """UPDATE awareness_items SET kind='expectation',owed_by='Ana',
           evidence=evidence||'[{"source":"mail","ref":"thread-1"}]'"""
    )
    changed = await service.change_plan(
        _mine(access), None, added.id, "loops", "Ana sends the scope", None, False
    )
    assert changed is not None and changed.due == due
    row = await database.fetchrow("SELECT * FROM awareness_items")
    assert row is not None
    assert (row["kind"], row["owed_by"], row["title"]) == (
        "expectation",
        "Ana",
        "Ana sends the scope",
    )
    assert [part["source"] for part in json.loads(row["evidence"])] == ["person", "mail"]
    moved = await service.change_plan(
        _mine(access), None, added.id, "upcoming", "The scope arrives", None, False
    )
    assert moved is not None and moved.list == "upcoming"
    assert await database.fetchval("SELECT kind FROM awareness_items") == "observation"
    moved = await service.change_plan(
        _mine(access), bot, added.id, "goals", "Scopes on time", None, False
    )
    assert moved is not None and moved.list == "goals"
    # The matter is closed. Only the names of its sources stay, so no source opens it again.
    left = await database.fetchrow("SELECT state,title,owed_by,evidence FROM awareness_items")
    assert left is not None and tuple(left)[:3] == ("dismissed", "", None)
    assert [part["ref"] for part in json.loads(left["evidence"])] == [None, "thread-1"]
    assert await service.remove_plan(_mine(access), None, added.id)
    assert await service.list_plan(_mine(access), None) == []


async def test_a_bot_that_rewrites_an_item_does_not_take_over_who_noticed_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    item = await _add(app_pool, await _claim(database, app_pool, access, first), "Send the scope")
    found = await _plan(
        app_pool,
        await _claim(database, app_pool, access, second),
        "plan_update",
        operation="change",
        list="loops",
        entry_id=item,
        text="Send the signed scope",
    )
    assert not found.is_error
    row = await database.fetchrow("SELECT title,noticed_by_bot_id FROM awareness_items")
    assert row is not None and tuple(row) == ("Send the signed scope", first)


# --- events ---------------------------------------------------------------------------------------


async def test_two_events_with_one_key_make_one_row_also_at_the_same_time(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, _ = await _seed(database)
    other = await _add_person(database, access.space_id, "member")
    for person in (access.user_id, other.user_id):
        await database.execute(
            "INSERT INTO person_initiative(space_id,audience_user_id) VALUES($1,$2)",
            access.space_id,
            person,
        )
    new = await asyncio.gather(
        *(_record(app_pool, access, _event("message-1", summary="x" * 900)) for _ in range(4))
    )
    assert sorted(new) == [False, False, False, True]
    assert not await _record(app_pool, access, _event("message-1"))
    assert await _record(
        app_pool, Access(access.space_id, other.user_id, "member"), _event("message-1")
    )
    rows = await database.fetch("SELECT summary,tainted FROM awareness_events ORDER BY summary")
    assert [(len(row["summary"]), row["tainted"]) for row in rows] == [
        (0, True),
        (SUMMARY_CHARACTERS, True),
    ]


async def test_a_check_removes_events_and_log_lines_past_their_time(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _claim(database, app_pool, access, bot)
    for days in (29, 31):
        at = datetime.now(UTC) - timedelta(days=days)
        await _record(app_pool, access, _event(f"day-{days}"))
        await database.execute(
            "UPDATE awareness_events SET created_at=$1 WHERE dedupe_key=$2", at, f"day-{days}"
        )
        await database.execute(
            """INSERT INTO awareness_log(id,space_id,audience_user_id,reason,created_at)
               VALUES($1,$2,$3,$4,$5)""",
            uuid7(),
            access.space_id,
            access.user_id,
            f"day-{days}",
            at,
        )
    await database.execute("UPDATE runs SET status='completed'")
    await database.execute(
        "UPDATE person_initiative SET next_check_at=now()-interval '1 second',next_outreach_at=NULL"
    )
    await InitiativeDispatcher(app_pool).run_due()
    kept = "SELECT array_agg(dedupe_key) FROM awareness_events WHERE source='mail:sample'"
    assert await database.fetchval(kept) == ["day-29"]
    assert await database.fetchval("SELECT array_agg(reason) FROM awareness_log") == ["day-29"]


# --- a bot whose conversations stay private -------------------------------------------------------


async def test_a_private_bot_adds_and_reads_nothing(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await _add(app_pool, await _claim(database, app_pool, access, first), "Send the scope")
    claim = await _claim(database, app_pool, access, second)
    service = MemoryPlans(app_pool)
    memory = await service.list_memory(_mine(access), second)
    assert memory is not None and not memory.keptPrivate
    assert await service.keep_private(_mine(access), second, True, False)
    memory = await service.list_memory(_mine(access), second)
    assert memory is not None and memory.keptPrivate
    assert not (await _recall(database, app_pool, claim)).messages
    assert (await _plan(app_pool, claim, "plan_read")).is_error
    refused = await _plan(
        app_pool, claim, "plan_update", operation="add", list="loops", text="Secret"
    )
    assert refused.is_error
    assert await database.fetchval("SELECT count(*) FROM awareness_items") == 1
    # Another person who uses the same bot made no such choice.
    other = Access(
        access.space_id, (await _add_person(database, access.space_id, "member")).user_id, "member"
    )
    memory = await service.list_memory(_mine(other), second)
    assert memory is not None and not memory.keptPrivate
    assert await service.keep_private(_mine(access), second, False, False)
    assert (await _recall(database, app_pool, claim)).messages


@pytest.mark.parametrize("remove", [False, True])
async def test_turning_it_on_removes_what_the_bot_added_only_when_asked(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, remove: bool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await _add(app_pool, await _claim(database, app_pool, access, first), "From the lead")
    claim = await _claim(database, app_pool, access, second)
    await _add(app_pool, claim, "From the second", "loops")
    await _add(app_pool, claim, "Closed one", "upcoming")
    await _add(app_pool, claim, "Goal of the second", "goals")
    await database.execute("UPDATE awareness_items SET state='done' WHERE title='Closed one'")
    await _record(app_pool, access, _event("second", bot=second))
    await _record(app_pool, access, _event("first", bot=first))
    service = MemoryPlans(app_pool)
    assert await service.keep_private(_mine(access), second, True, remove)
    left = {entry.text for entry in await service.list_plan(_mine(access), None) or []}
    theirs = {"From the second", "Goal of the second"}
    assert left == {"From the lead"} | (set() if remove else theirs)
    assert await database.fetchval("SELECT count(*) FROM awareness_items") == (1 if remove else 3)
    assert await database.fetchval("SELECT count(*) FROM awareness_events") == (1 if remove else 2)


async def test_a_lead_cannot_be_private_and_a_private_bot_cannot_lead(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, first = await _seed(database)
    second = await _bot(database, access.space_id, "Second")
    await _claim(database, app_pool, access, second)
    await _claim(database, app_pool, access, first)
    lead = await database.fetchval("SELECT lead_bot_id FROM person_initiative")
    assert lead == second
    service = MemoryPlans(app_pool)
    with pytest.raises(MemoryProblem, match="lead bot"):
        await service.keep_private(_mine(access), second, True, True)
    memory = await service.list_memory(_mine(access), second)
    assert memory is not None and not memory.keptPrivate
    assert await service.keep_private(_mine(access), first, True, False)
    with pytest.raises(ScheduleProblem, match="private"):
        await Initiative(app_pool, DEFAULT).lead(
            access, SetInitiativeLeadRequest(botId=first, timeZone="UTC")
        )
    # Nor does the role reach it by itself, from a lead that was removed or as the first free bot.
    await database.execute("UPDATE bots SET status='removed' WHERE id=$1", second)
    await database.execute("UPDATE runs SET status='completed'")
    await database.execute(
        "UPDATE person_initiative SET next_check_at=now()-interval '1 second',next_outreach_at=NULL"
    )
    await InitiativeDispatcher(app_pool).run_due()
    await _claim(database, app_pool, access, first)
    assert await database.fetchval("SELECT lead_bot_id FROM person_initiative") is None


# --- the upgrade ----------------------------------------------------------------------------------


@pytest.fixture
async def before_upgrade(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncpg.Connection[Any]]:
    async with database_before(monkeypatch, MIGRATION) as connection:
        yield connection


async def test_the_upgrade_keeps_every_plan_entry(
    before_upgrade: asyncpg.Connection[Any],
) -> None:
    database = before_upgrade
    access, bot = await _seed(database)
    entry = {
        "id": str(uuid4()),
        "text": "Send the scope",
        "due": "2027-01-08T09:00:00-05:00",
        "source": "conversation",
        "source_ref": "message-1",
        "tainted": True,
        "updated_at": "2026-12-20T10:00:00.25+00:00",
        "bot_id": str(bot),
    }
    twin = {**entry, "text": "Same id", "updated_at": "2026-12-21T10:00:00+00:00", "bot_id": None}
    odd = {"id": "x", "text": "Written by hand", "due": "soon", "updated_at": "then"}
    goal = {**entry, "id": str(uuid4()), "text": "Grow"}
    changed = datetime(2026, 12, 22, 8, tzinfo=UTC)
    await database.execute(
        """INSERT INTO person_plans(space_id,audience_user_id,content,updated_at)
           VALUES($1,$2,$3::jsonb,$4)""",
        access.space_id,
        access.user_id,
        json.dumps({"goals": [goal], "upcoming": [odd], "loops": [entry, twin], "ideas": []}),
        changed,
    )
    await _migrate(database)
    await database.execute("DELETE FROM sys.python_migrations WHERE migration_id=$1", MIGRATION)
    await _migrate(database)
    rows = {row["title"]: row for row in await database.fetch("SELECT * FROM awareness_items")}
    assert rows.keys() == {"Send the scope", "Same id", "Written by hand"}
    kept = rows["Send the scope"]
    assert str(kept["id"]) == entry["id"] != str(rows["Same id"]["id"])
    assert kept["due_at"] == datetime(2027, 1, 8, 14, tzinfo=UTC)
    assert (kept["kind"], kept["tainted"], kept["noticed_by_bot_id"]) == ("promise", True, bot)
    assert json.loads(kept["evidence"]) == [{"source": "conversation", "ref": "message-1"}]
    assert rows["Written by hand"]["kind"] == "observation"
    assert rows["Written by hand"]["updated_at"] == changed
    await database.execute("SELECT set_config('app.current_space',$1,false)", str(access.space_id))
    content, at = await items.read_plan(database, access.user_id)
    assert content is not None and at == changed
    assert [e["text"] for e in content["loops"]] == ["Send the scope", "Same id"]
    assert content["goals"] == [goal]
    assert (
        await database.fetchval(
            """SELECT count(*) FROM pg_class WHERE relforcerowsecurity
           AND relname IN ('awareness_items','person_plans','bots')"""
        )
        == 3
    )


async def test_the_upgrade_clears_due_dates_nobody_means(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with database_before(monkeypatch, "20261227100000_PlanDueDates") as database:
        access, bot = await _seed(database)
        far, last = "0001-01-01T00:00:00+00:00", "9999-12-31T23:59:59+00:00"
        good = "2027-01-08T09:00:00-05:00"
        content = {
            "goals": [
                {"id": str(uuid4()), "text": f"Goal {due}", "due": due, "tainted": True}
                for due in (far, good, None, last, "soon")
            ]
            + [{"id": str(uuid4()), "text": "No date at all"}],
            "ideas": [],
        }
        changed = datetime(2026, 12, 22, 8, tzinfo=UTC)
        await database.execute(
            """INSERT INTO person_plans(space_id,audience_user_id,content,updated_at)
               VALUES($1,$2,$3::jsonb,$4)""",
            access.space_id,
            access.user_id,
            json.dumps(content),
            changed,
        )
        look = datetime(2027, 1, 2, tzinfo=UTC)
        for title, due, check, reason in (
            ("Far", far, far, None),
            ("Asked", far, look.isoformat(), "See whether it came"),
            ("Good", good, good, None),
            ("Last", last, last, None),
        ):
            await database.execute(
                """INSERT INTO awareness_items(id,space_id,audience_user_id,kind,title,owed_by,
                     due_at,next_check_at,check_reason,updated_at,noticed_by_bot_id)
                   VALUES($1,$2,$3,'expectation',$4,'Sam',$5,$6,$7,$8,$9)""",
                uuid4(),
                access.space_id,
                access.user_id,
                title,
                datetime.fromisoformat(due),
                datetime.fromisoformat(check),
                reason,
                changed,
                bot,
            )
        await _migrate(database)
        rows = await database.fetch(
            "SELECT title,due_at,next_check_at,state,updated_at FROM awareness_items"
        )
        when = datetime.fromisoformat(good)
        assert {row["title"]: tuple(row)[1:] for row in rows} == {
            "Far": (None, None, "open", changed),
            "Asked": (None, look, "open", changed),
            "Good": (when, when, "open", changed),
            "Last": (None, None, "open", changed),
        }
        plan = await database.fetchrow("SELECT content::text,updated_at FROM person_plans")
        assert plan is not None and plan["updated_at"] == changed
        for goal in content["goals"]:
            if goal.get("due") in (far, last):
                goal["due"] = None
        assert json.loads(plan["content"]) == content
        assert (
            await database.fetchval(
                """SELECT count(*) FROM pg_class WHERE relforcerowsecurity
                   AND relname IN ('awareness_items','person_plans')"""
            )
            == 2
        )


async def test_shared_run_keeps_awareness_out_of_the_model_request(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from test_run_shaping_postgres import _world

    async with _world(database, app_pool) as world:
        bot = UUID(world.bot)
        user = await database.fetchval("SELECT created_by_user_id FROM bots WHERE id=$1", bot)
        access = Access(world.space, user, "owner")
        await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", bot)
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
               SELECT $1,$2,id,'allow','current',$3 FROM tools
               WHERE space_id=$1 AND name IN ('plan.read','plan.update') ON CONFLICT DO NOTHING""",
            world.space,
            bot,
            user,
        )
        claim = await _claim(database, app_pool, access, bot)
        item = await _add(app_pool, claim, "Private itinerary")
        await database.execute("UPDATE runs SET status='completed' WHERE id=$1", claim.run)
        assert await _record(app_pool, access, _event("flight", summary="Private flight"))
        async with claim.scope(app_pool).begin() as work:
            await log.note(
                work.connection,
                world.space,
                user,
                "already_raised",
                datetime.now(UTC),
                item=UUID(item),
            )
            await work.commit()
        await world.run(str(claim.thread), "Private question")
        assert "Private itinerary" in json.dumps(world.called[-1]["messages"])
        assert {"plan_read", "plan_update"} <= {
            t["function"]["name"] for t in world.called[-1]["tools"]
        }

        shared = uuid7()
        everyone = UUID(int=0)
        await database.execute(
            """INSERT INTO threads(id,space_id,bot_id,owner_user_id,audience_user_id,origin)
               VALUES($1,$2,$3,$4,$5,'chat')""",
            shared,
            world.space,
            bot,
            user,
            everyone,
        )
        world.called.clear()
        run = await world.run(str(shared), "Shared question")
        assert (await world.status(run))["status"] == "completed"
        assert world.called
        for body in world.called:
            assert not any(
                t["function"]["name"].startswith("plan_") for t in body.get("tools") or []
            )
            for marker in (item, "Private itinerary", "Private flight", "already_raised"):
                assert marker not in json.dumps(body)
        shared_claim = Claim(run, world.space, user, "test", 1, shared, bot, everyone)
        assert (await _plan(app_pool, shared_claim, "plan_read")).is_error
        other = await _add_person(database, world.space, "member")
        scope = TenantScope(app_pool.raw_pool, TenantContext(world.space, other.user_id))
        async with scope.begin() as work:
            messages = await work.connection.fetch(
                "SELECT parts FROM messages WHERE thread_id=$1", shared
            )
            events = await work.connection.fetch("SELECT data FROM run_events WHERE run_id=$1", run)
            assert "Shared question" in str(messages) and events
            for marker in (item, "Private itinerary", "Private flight", "already_raised"):
                assert marker not in str((messages, events))
