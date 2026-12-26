"""The person can see and act on what their lead did. Other members cannot."""

from typing import Any, get_args
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from scenario_world import Scenario, scenario_world
from test_dreams_postgres import ALL, dream, dream_world
from test_looks_postgres import ASK_FOR_IT, READ_MAIL, _notes, _promised
from test_one_lead_postgres import _served
from test_schedules_postgres import _add_person

from drover.awareness import log
from drover.data import DatabasePool
from drover.schedules.activity import REASONS


async def _read(s: Scenario, query: str = "") -> dict[str, Any]:
    response = await s.world.client.get(s.world.prefix + "/me/initiative/activity" + query)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_a_draft_leads_back_to_its_mail_and_decision_and_the_charge_is_counted_once(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with scenario_world(database, app_pool, monkeypatch) as s:
        row = await _promised(s)
        [opened] = (await _read(s, "?view=open"))["items"]
        assert opened["id"] == str(row["id"]) and opened["nextCheckAt"] == opened["due"]
        assert opened["noticedBy"] and "signed scope" in opened["sources"][0]["label"]
        await s.until_due()
        await s.check(READ_MAIL, ASK_FOR_IT)
        message = await database.fetchval(
            "SELECT message_id FROM initiative_outreach WHERE kind='draft_ready'"
        )
        assert message
        [why] = (await _read(s, f"?messageId={message}"))["activity"]
        assert (
            why["reason"] == REASONS["raised_with_draft"] and why["items"][0]["id"] == opened["id"]
        )
        await database.execute("UPDATE usage_records SET cost=0.003,currency='USD'")
        total = await database.fetchval(
            """SELECT sum(u.cost) FROM usage_records u JOIN runs r ON u.root_run_id=r.id WHERE r.trigger='initiative'"""
        )
        assert total
        lines = (await _read(s))["activity"]
        assert any(line["kind"] == "check" and line["items"] for line in lines)
        [priced] = (await _read(s, f"?messageId={message}"))["activity"]
        assert priced["costs"][0]["amount"] > 0
        assert sum(c["amount"] for line in lines for c in line["costs"]) == pytest.approx(
            float(total)
        )
        await database.execute("UPDATE tool_connection_credentials SET status='needs_reconnect'")
        [hidden] = (await _read(s, f"?messageId={message}"))["activity"]
        assert hidden["items"][0]["sources"] == [
            {"label": "Source no longer available", "threadId": None, "messageId": None}
        ]
        assert "You'll have" not in str(hidden)


@pytest.mark.parametrize("done", [True, False])
async def test_a_person_can_finish_or_dismiss_and_an_owner_cannot_read_or_change_it(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    done: bool,
) -> None:
    async with scenario_world(database, app_pool, monkeypatch) as s:
        row = await _notes(s)
        item = row["id"]
        prefix = s.world.prefix
        path = f"{prefix}/me/plan/{item}"
        await log.note(
            database,
            s.world.space,
            s.access.user_id,
            "muted",
            row["created_at"],
            item=item,
            bot=s.lead,
        )
        [opened] = (await _read(s, "?view=open"))["items"]
        assert opened["sources"][0]["messageId"]
        quiet = (await _read(s, "?view=quiet"))["activity"]
        assert any(
            line["reason"] == REASONS["muted"] and line["items"] == [opened] for line in quiet
        )
        assert all(line["kind"] != "quiet" for line in (await _read(s))["activity"])
        owner = await _add_person(database, s.world.space, "owner")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_served(app_pool, owner)), base_url="https://test"
        ) as client:
            for view in ("open", "quiet", "activity"):
                reply = await client.get(f"{prefix}/me/initiative/activity?view={view}")
                assert reply.json() == {"items": [], "activity": []}
            assert (await client.post(path + "/done")).status_code == 404
            assert (await client.delete(path)).status_code == 404
        await database.execute(
            "UPDATE messages SET withheld=true WHERE id=$1", UUID(opened["sources"][0]["messageId"])
        )
        [changed] = (await _read(s, "?view=open"))["items"]
        assert changed["sources"][0]["label"] == "Source no longer available"
        edit = await s.world.client.put(path, json={"list": "loops", "text": "Change the estimate"})
        assert edit.status_code == 200, edit.text
        reply = (
            await s.world.client.post(path + "/done") if done else await s.world.client.delete(path)
        )
        assert reply.status_code == 204, reply.text
        assert (await _read(s, "?view=open"))["items"] == []
        assert await database.fetchval("SELECT state FROM awareness_items WHERE id=$1", item) == (
            "done" if done else "dismissed"
        )
        assert (await _read(s, f"?messageId={uuid4()}"))["activity"] == []


async def test_applied_overnight_changes_can_be_undone_from_activity(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with dream_world(database, app_pool) as world:
        await dream(world, ALL)
        path = world.prefix + "/me/initiative/activity"
        reply = await world.client.get(path)
        [applied] = [line for line in reply.json()["activity"] if line["dreamId"]]
        assert applied["kind"] == "dream"
        undone = await world.client.post(f"{world.prefix}/dreams/{applied['dreamId']}/undo")
        assert undone.status_code == 200, undone.text
        assert not any(
            line["dreamId"] for line in (await world.client.get(path)).json()["activity"]
        )


def test_every_decision_has_a_plain_language_explanation() -> None:
    assert set(get_args(log.Reason.__value__)) == set(REASONS)
