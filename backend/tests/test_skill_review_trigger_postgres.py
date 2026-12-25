"""When a bot looks back at a conversation that went quiet: decided in code, before any model call."""

import json
from uuid import UUID

import asyncpg
import pytest
from skill_review_world import FIXED, answer, check, listed, quiet, review, review_world, talk
from test_run_shaping_postgres import _World

from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy


async def test_idle_window_and_turns_are_both_required_before_any_model_call(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        await talk(world, 5)
        asked = len(world.called)
        await quiet(world)
        assert await check(world) == [], "one turn is missing"

        await talk(world, 1, uses=None)
        assert await check(world) == [], "it did not go quiet"
        await quiet(world, 9)
        assert await check(world) == [], "it is quiet for 9 of 10 minutes"
        await quiet(world, 3 * 24 * 60)
        assert await check(world) == [], "it went quiet days ago"
        await quiet(world)
        [run] = await check(world)
        assert len(world.called) == asked + 1, "only the turn itself asked the model"
        started = await database.fetchrow(
            """SELECT r.trigger,t.origin,t.archived_at IS NOT NULL hidden,t.audience_user_id=
               r.principal_user_id private FROM runs r JOIN threads t ON t.id=r.thread_id
               WHERE r.id=$1""",
            run,
        )
        assert started is not None
        assert tuple(started) == ("initiative", "initiative", True, True)


async def test_the_bots_own_window_and_turns_are_used(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        bot = f"{world.prefix}/bots/{world.bot}/definition"
        kept = (await world.client.get(bot)).json()["memorySettings"]
        assert (kept["skillReviewMinutes"], kept["skillReviewTurns"]) == (None, None)
        for wrong in ({"skillReviewMinutes": 0}, {"skillReviewTurns": 201}):
            refused = await world.client.put(bot, json={"memorySettings": kept | wrong})
            assert refused.status_code == 400
        chosen = kept | {"skillReviewMinutes": 30, "skillReviewTurns": 2}
        saved = await world.client.put(bot, json={"memorySettings": chosen})
        assert saved.json()["memorySettings"] == chosen
        # A client that does not know the two settings leaves them as they were.
        older = {k: v for k, v in kept.items() if not k.startswith("skillReview")}
        saved = await world.client.put(bot, json={"memorySettings": older})
        assert saved.json()["memorySettings"] == chosen

        await talk(world, 2)
        await quiet(world, 20)
        assert await check(world) == []
        await quiet(world, 31)
        assert len(await check(world)) == 1


async def test_a_nearly_full_context_needs_fewer_turns(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        await talk(world, 1)
        await quiet(world)
        for tokens, reviews in ((50_000, 0), (60_000, 1)):
            use = json.dumps({"tokens": tokens, "size": 64_000, "parts": {}})
            await database.execute("UPDATE runs SET context_use=$1::jsonb", use)
            assert len(await check(world)) == reviews


async def test_a_conversation_without_tools_or_skills_is_left_alone(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        await talk(world, 6, uses=None)
        await quiet(world)
        assert await check(world) == []


async def _set(world: _World, change: str, value: object) -> None:
    await world.database.execute(f"UPDATE {change}=$1", value)


async def test_off_paused_and_member_conversations_start_no_review(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        await talk(world)
        await quiet(world)
        paused = await database.fetchval("SELECT now()+interval '1 hour'")
        for change, off, back in (
            ("person_initiative SET level", "off", "draft"),
            ("person_initiative SET paused_until", paused, None),
            ("bots SET initiative_allowed", False, True),
            ("memberships SET role", "member", "owner"),
            (
                "spaces SET settings",
                json.dumps({"bots_may_propose_skills": False}),
                json.dumps({"bots_may_propose_skills": True}),
            ),
        ):
            await _set(world, change, off)
            assert await check(world) == [], change
            await _set(world, change, back)
        for rule in ("AllowBotsProposingSkills", "AllowInitiative"):
            values = dict(DEFAULT.values) | {rule: "false"}
            assert await check(world, Policy(DEFAULT.preset, values, DEFAULT.terms)) == [], rule
        assert len(await check(world)) == 1, "with everything on, the same conversation is reviewed"


async def test_one_waiting_review_per_conversation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with review_world(database, app_pool) as world:
        thread = await talk(world)
        await quiet(world)
        [run] = await check(world)
        assert await check(world) == [run], "a review under way is not joined by another"
        await database.execute("UPDATE runs SET status='cancelled' WHERE id=$1", run)
        assert await check(world) == [], "the same messages are looked at once"

        await talk(world)
        await quiet(world)
        await review(world, FIXED)
        [waiting] = await listed(world, thread)
        assert waiting["status"] == "waiting"
        await talk(world)
        await quiet(world)
        assert await check(world) == [], "the first proposal was not answered"

        assert (await answer(world, waiting["id"], "decision", approved=False)).status_code == 200
        assert len(await check(world)) == 1


@pytest.mark.parametrize("gone", ["skill", "bot", "edited"])
async def test_a_proposal_closes_when_what_it_is_about_changes(
    database: asyncpg.Connection, app_pool: DatabasePool, gone: str
) -> None:
    async with review_world(database, app_pool) as world:
        thread = await talk(world)
        await quiet(world)
        await review(world, FIXED)
        [waiting] = await listed(world, thread)
        skill = f"{world.prefix}/skills/{waiting['skillId']}"
        if gone == "skill":
            assert (await world.client.delete(skill)).status_code == 204
        elif gone == "edited":
            body = waiting["before"] | {"steps": "1. Ask first."}
            assert (await world.client.put(skill, json=body)).status_code == 200
        else:
            await database.execute("UPDATE bots SET status='removed' WHERE id=$1", UUID(world.bot))
        [closed] = await listed(world, thread)
        assert (closed["status"], closed["canDecide"]) == ("closed", False)
        refused = await answer(world, waiting["id"], "decision", approved=True, **waiting["values"])
        assert refused.status_code == 409
        assert "so this proposal is closed" in refused.json()["title"]
        assert await database.fetchval("SELECT status FROM skill_proposals") == "closed"
