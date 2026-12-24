"""A bot proposes a skill during a run. A person approves the exact words, through a real run."""

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _events, _World, _world
from test_skill_runs_postgres import _call, _offered, _result, _skill, _thread

from drover.data import DatabasePool
from drover.policy import Policy
from drover.push.service import Devices
from drover.skills.document import read
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

VALUES = {
    "name": "export-report",
    "description": "When the report is asked for.",
    "steps": "1. Open the quarterly page.\n2. Export it.",
}
OWN = "An owner or admin of this space can save this."


async def _allow(world: _World, effect: str = "allow") -> None:
    """The space lets bots propose, and this bot holds both tools."""
    on = await world.client.put(world.prefix + "/skills/bot-proposals", json={"enabled": True})
    assert on.status_code == 200, on.text
    await world.database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           SELECT space_id,$1,id,$2,'current' FROM tools WHERE name LIKE 'skill.propose%'""",
        UUID(world.bot),
        effect,
    )


def _proposes(tool: str, values: dict[str, Any]) -> Callable[[dict[str, Any]], web.Response]:
    """A model that proposes once in a turn, then answers."""

    def answer(body: dict[str, Any]) -> web.Response:
        if body["messages"][-1]["role"] == "tool":
            return _chunks({"role": "assistant", "content": "Done"}, "stop")
        return _call(tool, values, f"call-{len(body['messages'])}")

    return answer


async def _proposal(
    world: _World, values: dict[str, Any] = VALUES, tool: str = "skill_propose"
) -> tuple[UUID, str]:
    world.reply[0] = _proposes(tool, values)
    run = await world.run(await _thread(world), "Keep how you did it")
    state = await world.status(run)
    assert state["status"] == "waiting", state
    call = await world.database.fetchval(
        "SELECT id FROM tool_calls WHERE run_id=$1 AND status='pending_approval'", run
    )
    return run, f"{world.prefix}/tool-calls/{call}"


async def _resume(world: _World, run: UUID) -> None:
    assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
    assert (await world.status(run))["status"] == "completed"


async def _saved(world: _World, values: dict[str, Any] = VALUES) -> str:
    """A skill this bot proposed and the person saved as it was."""
    run, call = await _proposal(world, values)
    answered = await world.client.post(call + "/skill-decision", json={"approved": True, **values})
    assert answered.status_code == 200, answered.text
    await _resume(world, run)
    return str(answered.json()["skillId"])


@pytest.mark.parametrize("effect", ["allow", "ask"])
async def test_always_asks_and_saves_only_after_approval(
    database: asyncpg.Connection, app_pool: DatabasePool, effect: str
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world, effect)
        run, call = await _proposal(world)
        assert await database.fetchval("SELECT count(*) FROM skills") == 0
        shown = (await world.client.get(call + "/skill-proposal")).json()
        assert shown == {
            "toolCallId": call.rsplit("/", 1)[1],
            "kind": "new",
            "state": "waiting",
            "canSave": True,
            "skillId": None,
            "values": VALUES,
            "before": None,
        }

        declined = await world.client.post(call + "/skill-decision", json={"approved": False})
        assert (declined.status_code, declined.json()["state"]) == (200, "declined")
        await _resume(world, run)
        assert json.loads(_result(world.called[-1])) == {"error": "The person declined this call."}
        assert await database.fetchval("SELECT count(*) FROM skills") == 0
        again = await world.client.post(call + "/skill-decision", json={"approved": True, **VALUES})
        assert again.status_code == 409

        run, call = await _proposal(world)
        saved = await world.client.post(call + "/skill-decision", json={"approved": True, **VALUES})
        assert (saved.status_code, saved.json()["state"]) == (200, "saved")
        await _resume(world, run)
        row = await database.fetchrow("SELECT * FROM skills")
        assert row is not None and str(row["id"]) == saved.json()["skillId"]
        assert (row["source"], row["trust"]) == ("bot", "untrusted")
        assert row["proposed_by_bot_id"] == UUID(world.bot)
        # On for the bot that proposed it, and for no other.
        assert [r["bot_id"] for r in await database.fetch("SELECT bot_id FROM bot_skills")] == [
            UUID(world.bot)
        ]
        [kept] = (await world.client.get(world.prefix + "/skills")).json()["skills"]
        assert kept["trusted"] is False
        assert kept["origin"] == {
            "source": "bot",
            "bot": "Sample",
            "person": "Example",
            "at": kept["origin"]["at"],
            "cameFrom": None,
            "url": None,
            "commit": None,
        }
        assert kept["origin"]["at"]


async def test_saved_text_is_what_the_person_edited(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        run, call = await _proposal(world)
        edited = {
            "name": "send-report",
            "description": "When someone wants the numbers.",
            "steps": "1. Open the yearly page.",
        }
        # A value that cannot be saved leaves the proposal waiting.
        for wrong, sentence in (
            ({"name": "Send Report"}, "Give the skill a name of up to 64"),
            ({"steps": " "}, "Write the steps of this skill."),
            ({"description": ""}, "Say when to use this skill."),
        ):
            refused = await world.client.post(
                call + "/skill-decision", json={"approved": True, **edited, **wrong}
            )
            assert refused.status_code == 400 and sentence in refused.json()["title"]
        assert await database.fetchval("SELECT count(*) FROM skills") == 0

        saved = await world.client.post(call + "/skill-decision", json={"approved": True, **edited})
        assert saved.status_code == 200 and saved.json()["values"] == edited
        await _resume(world, run)
        document = await database.fetchval("SELECT document FROM skills")
        found = read(document)
        assert {"name": found.name, "description": found.description, "steps": found.steps} == (
            edited
        )
        told = json.loads(_result(world.called[-1]))
        assert told == {"saved": True, "skill_id": saved.json()["skillId"], **edited}
        assert "quarterly" not in _result(world.called[-1])

        # A later edit by a person does not make a bot's words trusted.
        changed = await world.client.put(
            f"{world.prefix}/skills/{saved.json()['skillId']}", json=edited | {"steps": "1. Mine."}
        )
        assert changed.status_code == 200 and changed.json()["trusted"] is False


async def test_generic_decision_cannot_approve_a_proposal(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        run, call = await _proposal(world)
        for approved in (True, False):
            answer = await world.client.post(call + "/decision", json={"approved": approved})
            assert answer.status_code == 409
        assert (await world.status(run))["status"] == "waiting"
        assert await database.fetchval("SELECT count(*) FROM skills") == 0

        # A notification offers no button either: a person reads the words first.
        user = await database.fetchval("SELECT id FROM users")
        monkeypatch.setattr(Devices, "find", AsyncMock(return_value=True))
        thread = await database.fetchval("SELECT thread_id FROM runs WHERE id=$1", run)
        devices = Devices(app_pool, user)
        told = await devices.wake("device", "approval.waiting", thread, user)
        assert told["needsApproval"] is True and told["approvalId"] is None
        space = told["spaceId"]
        assert isinstance(space, UUID)
        preview = await devices.wake_text(space, "approval.waiting", thread, True, run)
        assert preview is not None and preview["needsApproval"] is True
        assert preview["approvalId"] is None and preview["approvalTool"] is None


async def test_cannot_change_a_person_written_or_imported_skill(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        await _skill(world, "written-here")
        await _skill(world, "from-outside")
        await database.execute(
            """UPDATE skills SET source='import',trust='untrusted',origin='example.test/skills'
               WHERE name='from-outside'"""
        )
        before = await database.fetch("SELECT * FROM skills ORDER BY name")
        for name in ("written-here", "from-outside", "nothing"):
            world.reply[0] = _proposes("skill_propose_change", {"skill": name, **VALUES})
            run = await world.run(await _thread(world), "Fix it")
            assert (await world.status(run))["status"] == "completed"
            assert "only a skill that you proposed" in _result(world.called[-1])
        assert await database.fetch("SELECT * FROM skills ORDER BY name") == before


async def test_a_bot_proposes_a_change_to_its_own_skill(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        skill = await _saved(world)
        same = {"skill": "export-report", **VALUES}
        world.reply[0] = _proposes("skill_propose_change", same)
        run = await world.run(await _thread(world), "Fix it")
        assert (await world.status(run))["status"] == "completed"
        assert "the words the skill already has" in _result(world.called[-1])

        better = VALUES | {"steps": "1. Open the new page."}
        run, call = await _proposal(world, same | better, "skill_propose_change")
        shown = (await world.client.get(call + "/skill-proposal")).json()
        assert (shown["kind"], shown["before"], shown["values"]) == ("change", VALUES, better)
        saved = await world.client.post(call + "/skill-decision", json={"approved": True, **better})
        assert saved.status_code == 200 and saved.json()["skillId"] == skill
        await _resume(world, run)
        assert "1. Open the new page." in await database.fetchval("SELECT document FROM skills")

        run, call = await _proposal(world, same, "skill_propose_change")
        assert (await world.client.delete(f"{world.prefix}/skills/{skill}")).status_code == 204
        gone = await world.client.post(call + "/skill-decision", json={"approved": True, **VALUES})
        assert gone.status_code == 409 and "no longer in the library" in gone.json()["title"]


async def test_values_that_cannot_be_saved_are_refused_before_a_person_is_asked(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        await _skill(world, "taken")
        for wrong, sentence in (
            ({"name": "Export Report"}, "Give the skill a name of up to 64"),
            ({"name": "taken"}, "Another skill is already named taken."),
            ({"description": "x" * 1025}, "Keep when to use it to 1,024 characters."),
            ({"steps": "x" * 20_000}, "A skill can have up to 20,000 characters."),
            ({"steps": "é" * 19_000}, "This skill is too long to propose."),
        ):
            world.reply[0] = _proposes("skill_propose", VALUES | wrong)
            run = await world.run(await _thread(world), "Keep it")
            assert (await world.status(run))["status"] == "completed"
            assert sentence in _result(world.called[-1])
            assert await _events(database, run, "tool.approval_requested") == []
        assert await database.fetchval("SELECT count(*) FROM skills") == 1


async def test_member_gets_403_and_their_run_does_not_wait(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        run, call = await _proposal(world)
        await database.execute("UPDATE memberships SET role='member'")
        shown = (await world.client.get(call + "/skill-proposal")).json()
        assert (shown["state"], shown["canSave"]) == ("waiting", False)
        for body in ({"approved": True, **VALUES}, {"approved": False}):
            answer = await world.client.post(call + "/skill-decision", json=body)
            assert answer.status_code == 403
        setting = world.prefix + "/skills/bot-proposals"
        assert (await world.client.put(setting, json={"enabled": False})).status_code == 403
        assert (await world.status(run))["status"] == "waiting"
        await world.client.post(f"{world.prefix}/runs/{run}/cancel")

        world.reply[0] = _proposes("skill_propose", VALUES)
        run = await world.run(await _thread(world), "Keep it")
        assert (await world.status(run))["status"] == "completed"
        assert json.loads(_result(world.called[-1])) == {"error": OWN}
        assert await database.fetchval("SELECT count(*) FROM skills") == 0


async def test_tools_are_not_offered_when_off(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    both = {"skill_propose", "skill_propose_change"}
    async with _world(database, app_pool) as world:
        thread = await _thread(world)
        await _allow(world)
        await world.run(thread, "Hi")
        assert both <= _offered(world.called[-1])

        off = Policy.resolve(overrides={"AllowBotsProposingSkills": "false"})
        sent = await world.client.post(
            f"{world.prefix}/threads/{thread}/messages", json={"text": "Hi"}
        )
        assert sent.status_code == 202
        assert await Runner(app_pool, Runtime(app_pool, world.vault, off).execute, off).run_one()
        assert not both & _offered(world.called[-1])

        run, call = await _proposal(world)
        setting = world.prefix + "/skills/bot-proposals"
        assert (await world.client.put(setting, json={"enabled": False})).status_code == 200
        library = (await world.client.get(world.prefix + "/skills")).json()
        assert (library["botsMayPropose"], library["botsMayProposeAllowed"]) == (False, True)
        late = await world.client.post(call + "/skill-decision", json={"approved": True, **VALUES})
        assert late.status_code == 409
        assert (await world.client.post(call + "/skill-decision", json={"approved": False})).json()[
            "state"
        ] == "declined"
        await _resume(world, run)
        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Done"}, "stop")
        await world.run(thread, "Hi")
        assert not both & _offered(world.called[-1])


async def test_audit_names_the_bot_and_the_person(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        skill = await _saved(world)
        user = await database.fetchval("SELECT user_id FROM memberships")
        rows = {
            row["action"]: (row["actor_kind"], row["actor_id"], json.loads(row["data"]))
            for row in await database.fetch("SELECT * FROM audit_log")
        }
        kind, actor, data = rows["skill.created"]
        assert (kind, actor) == ("user", user)
        assert data["proposed_by_bot_id"] == world.bot
        assert data["proposed_by_bot_name"] == "Sample"
        assert rows["skill.enabled"][2]["skill_id"] == skill
        changed = rows["space.bot_skill_proposals_changed"][2]["changes"]
        assert changed == {"enabled": {"before": False, "after": True}}


async def test_an_approved_proposal_stays_saved_when_the_setting_goes_off_before_the_run_resumes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _allow(world)
        run, call = await _proposal(world)
        saved = await world.client.post(call + "/skill-decision", json={"approved": True, **VALUES})
        assert saved.status_code == 200
        await world.client.put(world.prefix + "/skills/bot-proposals", json={"enabled": False})
        await _resume(world, run)
        assert json.loads(_result(world.called[-1]))["saved"] is True
        assert (await world.client.get(call + "/skill-proposal")).json()["state"] == "saved"
        assert [e["outcome"] for e in await _events(database, run, "tool.completed")] == [
            "completed"
        ]
