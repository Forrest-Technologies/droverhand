"""What a planning pass may do by the person's level (InitiativeGateTests.cs), and its wiring."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
import pytest
from test_initiative_outreach import _check, _person, _say

from drover.agents import ToolCallRequest
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.schedules.initiative import MEMORY_TOOLS, PLAN_TOOLS, Gate
from drover.worker.ledger import Claim
from drover.worker.tools import Governor

ALL = frozenset({"conversations", "notes", "tool_reads"})
MEMORY = ["memory.save", "memory.change", "memory.forget", "memory.list"]


@pytest.mark.parametrize(
    ("level", "read", "write", "send"),
    [("suggest", True, False, False), ("draft", True, True, True), ("act", True, True, True)],
)
def test_a_level_offers_read_tools_and_changing_tools_as_it_allows(
    level: str, read: bool, write: bool, send: bool
) -> None:
    gate = Gate(level, ALL)
    assert gate.offers("test.read", "Read") is read
    assert gate.offers("test.write", "Write") is write
    assert gate.offers("mail.send", "Write") is send


@pytest.mark.parametrize("level", ["suggest", "draft", "act"])
def test_the_plan_tools_are_offered_at_every_level(level: str) -> None:
    gate = Gate(level, frozenset({"conversations"}))
    assert all(gate.offers(name, "Write") for name in PLAN_TOOLS)


def test_what_the_person_did_not_let_the_pass_read_is_not_offered() -> None:
    no_tools = Gate("act", frozenset({"conversations", "notes"}))
    no_notes = Gate("act", frozenset({"conversations", "tool_reads"}))
    assert not no_tools.offers("test.read", "Read")
    assert no_tools.offers(MEMORY[3], "Read")
    assert not no_notes.offers(MEMORY[3], "Read")
    assert not no_notes.offers(MEMORY[0], "Write")
    assert no_notes.offers("test.read", "Read")
    assert set(MEMORY) == MEMORY_TOOLS


def test_suggest_offers_no_memory_tool_that_changes_a_note() -> None:
    gate = Gate("suggest", ALL)
    assert gate.offers(MEMORY[3], "Read")
    assert not gate.offers(MEMORY[0], "Write")
    assert not gate.offers(MEMORY[2], "Write")


@pytest.mark.parametrize(
    ("level", "sensitivity", "granted", "tainted", "expected"),
    [
        ("suggest", "Read", "allow", False, "allow"),
        ("suggest", "Write", "allow", False, "deny"),
        ("draft", "Read", "allow", False, "allow"),
        ("draft", "Write", "allow", False, "ask"),
        ("draft", "Write", "ask", False, "ask"),
        ("draft", "Write", "deny", False, "deny"),
        ("act", "Write", "allow", False, "allow"),
        ("act", "Write", "ask", False, "ask"),
        ("act", "Write", "deny", False, "deny"),
        ("act", "Write", "allow", True, "ask"),
        ("act", "Read", "allow", True, "allow"),
    ],
)
def test_the_effect_of_a_call_is_never_more_than_the_grant_and_follows_the_level(
    level: str, sensitivity: str, granted: str, tainted: bool, expected: str
) -> None:
    gate = Gate(level, ALL)
    effect = gate.effect_for("test.tool", sensitivity, granted, tainted=tainted, connected=False)
    assert effect == expected


def test_draft_keeps_a_connected_tool_on_its_grant() -> None:
    gate = Gate("draft", ALL)
    assert gate.effect_for("docs.write", "Write", "allow", tainted=False, connected=True) == "allow"


def test_a_person_who_allows_it_lets_a_tainted_act_pass_use_its_grants() -> None:
    gate = Gate("act", ALL, "allow")
    assert gate.effect_for("mail.send", "Write", "allow", tainted=True, connected=False) == "allow"
    assert gate.effect_for("mail.send", "Write", "ask", tainted=True, connected=False) == "ask"


def test_a_tool_that_is_not_offered_is_denied_whatever_it_was_granted() -> None:
    gate = Gate("suggest", ALL, "allow")
    assert gate.effect_for("mail.send", "Write", "allow", tainted=False, connected=False) == "deny"


@pytest.mark.parametrize(
    ("level", "after", "sensitivity", "expected"),
    [
        ("act", "ask", "Write", True),
        ("act", "ask", "Read", False),
        ("act", "allow", "Write", False),
        ("draft", "ask", "Write", False),
        ("suggest", "ask", "Write", False),
    ],
)
def test_only_a_changing_tool_of_an_act_pass_that_asks_after_untrusted_text_may_be_held_later(
    level: str, after: str, sensitivity: str, expected: bool
) -> None:
    assert Gate(level, ALL, after).may_ask_later("mail.send", sensitivity) is expected


# --- wiring: the run's own tool filter -----------------------------------------------------------


async def _pass(
    database: asyncpg.Connection[Any], pool: DatabasePool, level: str, **columns: object
) -> Governor:
    space, bot, user = await _person(database, level=level, **columns)
    claim = Claim(UUID(int=0), space, user, "w", 1, UUID(int=0), bot, user)
    async with claim.begin(pool) as work:
        await seed_tools(work, space)
        await work.connection.execute(
            "INSERT INTO bot_ancestors VALUES ($1,$2,$2,0) ON CONFLICT DO NOTHING", space, bot
        )
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               SELECT space_id,$1,id,'allow','current' FROM tools
               WHERE name IN ('time.now','delegate','plan.update','plan.read')""",
            bot,
        )
        await work.commit()
    await _check(database, pool, bot)
    await _say(database, space, bot, user, "Look at the budget.")
    assert await _check(database, pool, bot) == 1
    run = await database.fetchrow(
        "SELECT id,thread_id FROM runs WHERE bot_id=$1 AND trigger='initiative'", bot
    )
    assert run is not None
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='w',attempt=1,
           lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        run["id"],
    )
    return Governor(pool, Claim(run["id"], space, user, "w", 1, run["thread_id"], bot, user))


async def _effects(pool: DatabasePool, governor: Governor) -> dict[str, str]:
    async with governor.claim.begin(pool) as work:
        return {name: g.effect for name, g in (await governor.grants(work)).items()}


async def test_a_suggest_pass_is_offered_reads_and_plan_tools_only(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    governor = await _pass(database, app_pool, "suggest")
    effects = await _effects(app_pool, governor)
    assert effects["time_now"] == "allow"
    assert effects["plan_update"] == "allow" and effects["plan_read"] == "allow"
    assert "delegate" not in effects


async def test_a_draft_pass_asks_a_person_before_a_built_in_action(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    governor = await _pass(database, app_pool, "draft")
    effects = await _effects(app_pool, governor)
    assert effects["delegate"] == "ask" and effects["time_now"] == "allow"
    assert effects["plan_update"] == "allow"


async def test_an_act_pass_runs_on_its_grant_until_it_reads_untrusted_text(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    governor = await _pass(database, app_pool, "act")
    effects = await _effects(app_pool, governor)
    assert effects["delegate"] == "allow" and effects["plan_update"] == "allow"
    tools, _ = await governor.prepare()
    held = {t.name: t.requires_approval for t in tools}
    assert held["delegate"], "a call that may ask later is built as one that can be held"
    assert not held["time_now"] and not held["plan_update"]
    decision = await governor.decide(
        ToolCallRequest(
            str(governor.claim.run),
            "call-1",
            next(t.tool_id for t in tools if t.name == "delegate"),
            "delegate",
            {"bot_id": str(UUID(int=1)), "task": "x"},
            False,
        )
    )
    assert decision.verdict == "run" and decision.reuse_consent, "it clears without a person"

    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", governor.claim.run)
    assert (await _effects(app_pool, governor))["delegate"] == "ask"


async def test_a_pass_whose_person_turned_initiative_off_is_offered_nothing(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    governor = await _pass(database, app_pool, "draft")
    await database.execute("UPDATE person_initiative SET level='off'")
    assert await _effects(app_pool, governor) == {}
