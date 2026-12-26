"""The lead's nightly review across bots, with real runs and a scripted model."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from aiohttp import web
from scenario_world import Say, scenario_world
from skill_review_world import says, sent
from test_dreams_postgres import (
    NOTHING,
    check,
    dream,
    dream_world,
    listed,
    next_night,
    night,
    plan,
    undo,
)
from test_initiative_outreach import _pass, _spoken
from test_run_shaping_postgres import _World

from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


async def _brief(world: _World) -> list[str]:
    db = world.database
    await night(world, inside=False)
    await db.execute("UPDATE person_initiative SET introduced_at=now(),last_brief_at=now()")
    await _pass(
        db,
        world.pool,
        world.space,
        UUID(world.bot),
        await db.fetchval("SELECT id FROM users"),
        '{"candidates":[],"brief":{"calendar":[],"suggestions":[]}}',
        brief=True,
    )
    return [json.loads(row["parts"])[0]["text"] for row in await _spoken(db)]


async def test_the_lead_picks_up_a_promise_to_another_bot_but_skips_private_bots_and_chats(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with scenario_world(database, app_pool, monkeypatch) as scenario:
        world = scenario.world
        other = await scenario.another_bot("Office")
        private = await scenario.another_bot("Personal")
        await database.execute(
            "UPDATE person_initiative SET private_bot_ids=ARRAY[$1::uuid]", private
        )
        source = await scenario.chat("I promised Ana the estimate", Say("OK"), bot=other)
        await scenario.chat("Private weekend plans", Say("Just here"), bot=private)
        chat = (await world.client.post(world.prefix + "/chats")).json()["id"]
        await world.run(chat, "Personal chat words")
        await night(world)
        promise = {"list": "loops", "text": "Send Ana the estimate", "message": "m1"}
        body = await dream(
            world, {"plan": [promise, promise | {"message": "m99", "text": "Not shown"}]}
        )
        assert "I promised Ana the estimate" in sent(body) and '"bot": "Office"' in sent(body)
        assert "Private weekend plans" not in sent(body) and "Personal chat words" not in sent(body)
        item = await scenario.item()
        assert item["state"] == "open" and item["noticed_by_bot_id"] == other
        assert json.loads(item["evidence"])[0]["ref"] == str(source)
        [updated] = await listed(world)
        assert updated["status"] == "applied" and updated["changes"][0]["source"][
            "messageId"
        ] == str(source)
        assert not await scenario.told()
        await next_night(world)
        await scenario.chat("Another private topic", Say("OK"), bot=private)
        assert await check(world) == []
        await undo(world, updated)
        assert not await database.fetchval("SELECT EXISTS(SELECT FROM awareness_items)")


async def test_making_a_bot_private_during_the_review_discards_the_answer(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with scenario_world(database, app_pool, monkeypatch) as scenario:
        world = scenario.world
        other = await scenario.another_bot("Office")
        await scenario.chat("I promised Ana the estimate", Say("OK"), bot=other)
        await night(world)
        [run] = await check(world)

        async def answer(body: dict[str, Any]) -> web.Response:
            assert "I promised Ana the estimate" in sent(body)
            await database.execute(
                "UPDATE person_initiative SET private_bot_ids=ARRAY[$1::uuid]", other
            )
            return says('{"plan":[{"list":"loops","text":"Send estimate","message":"m1"}]}')(body)

        world.reply[0] = answer
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        assert (await world.status(run))["status"] == "completed"
        assert await listed(world) == []
        assert not await database.fetchval("SELECT EXISTS(SELECT FROM awareness_items)")
        assert await database.fetchval("SELECT status='closed' AND seen IS NULL FROM dreams")


async def test_notes_stay_with_the_bot_that_wrote_them_and_mixed_merges_are_refused(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with scenario_world(database, app_pool, monkeypatch) as scenario:
        world = scenario.world
        other = await scenario.another_bot("Studio")
        private = await scenario.another_bot("Personal")
        await database.execute(
            "UPDATE person_initiative SET private_bot_ids=ARRAY[$1::uuid]", private
        )
        await database.execute("""UPDATE bots SET memory_settings='{"enabled":true}'""")
        for bot, text in [
            (scenario.lead, "Ana at work"),
            (other, "Ana designs"),
            (private, "Secret note"),
        ]:
            await database.execute(
                """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,written_by_user_id)
                   VALUES(gen_random_uuid(),$1,$2,$3,$4,$2)""",
                world.space,
                scenario.access.user_id,
                bot,
                text,
            )
        await night(world)
        body = await dream(
            world,
            {
                "notes": [
                    {"from": ["n1", "n2"], "text": "Mixed"},
                    {"from": ["n2"], "text": "Ana leads design"},
                ]
            },
        )
        assert "Secret note" not in sent(body)
        assert await listed(world) == []
        [proposal] = (await world.client.get(f"{world.prefix}/bots/{other}/dreams")).json()[
            "dreams"
        ]
        assert proposal["status"] == "waiting"
        assert (
            await database.fetchval("SELECT text FROM memories WHERE bot_id=$1", other)
            == "Ana designs"
        )
        result = await world.client.post(
            f"{world.prefix}/dreams/{proposal['id']}/decision", json={"approved": True}
        )
        assert result.status_code == 200, result.text
        assert (
            await database.fetchval("SELECT text FROM memories WHERE bot_id=$1", other)
            == "Ana leads design"
        )
        assert (
            await database.fetchval("SELECT text FROM memories WHERE bot_id=$1", scenario.lead)
            == "Ana at work"
        )


async def test_only_three_distinct_dated_examples_make_a_pattern_and_only_today_gets_a_brief(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        await database.execute(
            """WITH numbered AS (SELECT id,row_number() OVER(ORDER BY created_at,id) AS n FROM memories)
               UPDATE memories m SET text='Invoices sent '||n, created_at=now()-(4-n)*interval '30 days'
               FROM numbered WHERE m.id=numbered.id"""
        )
        pattern = {
            "list": "upcoming",
            "text": "Prepare this month’s invoices",
            "due": (datetime.now(UTC) + timedelta(days=2)).date().isoformat(),
        }
        body = await dream(
            world,
            {
                "plan": [
                    pattern | {"examples": examples}
                    for examples in (
                        ["n1", "n2"],
                        ["n1", "n2", "n2"],
                        ["n1", "n2", "n9"],
                        ["n1", "n2", "n3"],
                    )
                ]
                + [pattern | {"text": "Also invoice", "examples": ["n3", "n2", "n1"]}]
            },
        )
        assert "Invoices sent" in sent(body)
        [row] = await database.fetch(
            "SELECT title,evidence FROM awareness_items WHERE kind='watch'"
        )
        assert row["title"] == pattern["text"] and len(json.loads(row["evidence"])) == 3
        assert await _brief(world) == []
        await database.execute("UPDATE awareness_items SET due_at=now() WHERE kind='watch'")
        [said] = await _brief(world)
        assert pattern["text"] in said and "Suggestions" in said
        assert await _brief(world) == [said]
        [edited] = await listed(world)
        assert not edited["canUndo"]  # We changed its due time after the review.


async def test_linked_items_get_one_line_and_one_reminder_and_can_be_unlinked(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        await plan(world, "loops", "Get Sam's budget")
        await database.execute("UPDATE awareness_items SET due_at=now()")
        await dream(world, {"plan": [{"link": ["p2", "p3"]}]})
        [change] = await listed(world)
        assert change["changes"][0]["kind"] == "linked"
        assert await database.fetchval(
            "SELECT bool_and(cardinality(related_item_ids)=1) FROM awareness_items"
        )
        [said] = await _brief(world)
        assert said.count("Due:") == 1
        assert await database.fetchval(
            "SELECT bool_and(raised_at IS NOT NULL) FROM awareness_items"
        )
        assert await _brief(world) == [said]
        await undo(world, change)
        assert await database.fetchval(
            "SELECT bool_and(related_item_ids='{}' AND raised_at IS NOT NULL) FROM awareness_items"
        )


async def test_a_quiet_night_closes_only_an_untouched_undated_item_without_a_model_call(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        due = UUID(await plan(world, "loops", "Pay Ana"))
        await database.execute(
            "UPDATE awareness_items SET due_at=now()+interval '1 week' WHERE id=$1", due
        )
        await dream(world, NOTHING)
        await next_night(world)
        await database.execute(
            """UPDATE awareness_items SET changed_at=now()-interval '31 days',
                 updated_at=now()-interval '31 days',created_at=now()-interval '32 days'"""
        )
        world.called.clear()
        assert await check(world) == [] and not world.called
        [closed] = await listed(world)
        assert closed["status"] == "applied" and closed["canUndo"]
        assert await database.fetchval("SELECT id FROM awareness_items WHERE state='open'") == due
        await undo(world, closed)
        assert (
            await database.fetchval("SELECT count(*) FROM awareness_items WHERE state='open'") == 2
        )
        await next_night(world)
        assert await check(world) == []
        assert (
            await database.fetchval("SELECT count(*) FROM awareness_items WHERE state='open'") == 2
        )


async def test_undo_preserves_a_later_edit_and_restores_the_other_waiting_item(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        original = await database.fetchval("SELECT id FROM awareness_items")
        await database.execute("UPDATE awareness_items SET state='waiting'")
        other = UUID(await plan(world, "loops", "Ask Ana"))
        await dream(
            world,
            {
                "plan": [
                    {"from": ["p2"], "text": "Ask Sam"},
                    {"from": ["p3"], "text": "Ask Ana today"},
                ]
            },
        )
        [change] = await listed(world)
        await database.execute(
            "UPDATE awareness_items SET title='My edit',updated_at=now() WHERE id=$1", other
        )
        undone = await undo(world, change)
        assert undone["kept"] == 1
        assert await database.fetchval(
            "SELECT state='waiting' AND title='Ask Sam about the budget' FROM awareness_items WHERE id=$1",
            original,
        )
        assert (
            await database.fetchval("SELECT title FROM awareness_items WHERE id=$1", other)
            == "My edit"
        )


async def test_undo_cannot_bring_back_an_item_the_person_forgot(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        await database.execute(
            """UPDATE awareness_items SET changed_at=now()-interval '31 days',
                 updated_at=now()-interval '31 days',created_at=now()-interval '32 days'"""
        )
        await dream(world, NOTHING)
        [change] = await listed(world)
        assert change["canUndo"]
        await database.execute("DELETE FROM awareness_items")
        [forgotten] = await listed(world)
        assert not forgotten["canUndo"]
        reply = await world.client.post(f"{world.prefix}/dreams/{change['id']}/undo")
        assert reply.status_code == 409
        assert not await database.fetchval("SELECT EXISTS(SELECT FROM awareness_items)")
