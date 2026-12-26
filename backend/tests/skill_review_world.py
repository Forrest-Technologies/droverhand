"""A conversation that went quiet, the check that looks for one, and the review it starts."""

import json
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import asyncpg
from aiohttp import web
from test_run_shaping_postgres import _chunks, _World, _world
from test_skill_runs_postgres import _loads, _skill, _thread

from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.schedules.dispatch import InitiativeDispatcher
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

NAME = "export-report"
FIXED = {
    "skill": NAME,
    "name": NAME,
    "description": "Use for export-report.",
    "steps": "1. Open the yearly page.",
    "what": "The report moved to the yearly page.",
}
NEW = {
    "skill": None,
    "name": "send-report",
    "description": "When the numbers are asked for.",
    "steps": "1. Export the report.\n2. Send it.",
    "what": "how you like the numbers sent",
}


def says(text: str) -> Callable[[dict[str, Any]], web.Response]:
    return lambda body: _chunks({"role": "assistant", "content": text}, "stop")


@asynccontextmanager
async def review_world(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> AsyncIterator[_World]:
    """A space that lets bots propose skills, with a bot that may take initiative and has a skill."""
    async with _world(database, app_pool) as world:
        on = await world.client.put(world.prefix + "/skills/bot-proposals", json={"enabled": True})
        assert on.status_code == 200, on.text
        await database.execute(
            "UPDATE bots SET initiative_allowed=true WHERE id=$1", UUID(world.bot)
        )
        await _skill(world, NAME)
        yield world


async def talk(world: _World, turns: int = 6, *, uses: str | None = NAME) -> str:
    """A conversation of this many turns. In the first, the bot reads the skill it ``uses``."""
    thread = await _thread(world)
    for turn in range(turns):
        world.reply[0] = _loads(uses) if uses and turn == 0 else says("Done")
        run = await world.run(thread, "Export the report, please")
        assert (await world.status(run))["status"] == "completed"
    return thread


async def quiet(world: _World, minutes: float = 11) -> None:
    """The last word of every conversation was said this long ago."""
    for change in ("runs SET finished_at", "threads SET last_activity_at"):
        await world.database.execute(
            f"UPDATE {change}=now()-make_interval(secs=>$1)",
            minutes * 60,
        )


async def check(world: _World, policy: Policy = DEFAULT) -> list[UUID]:
    """The next check of the initiative loop, and the reviews that wait to run after it. The person
    lets the planning pass read no conversation, so only a review starts."""
    await world.database.execute(
        """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',sources='["notes"]'"""
    )
    await InitiativeDispatcher(world.pool, policy).run_due()
    return [
        row["id"]
        for row in await world.database.fetch(
            """SELECT r.id FROM runs r JOIN threads t ON t.id=r.thread_id
               WHERE t.reviews_thread_id IS NOT NULL AND r.status='queued'"""
        )
    ]


def sent(body: dict[str, Any]) -> str:
    """The quoted conversation and skills a review was given."""
    return str(next(m["content"] for m in body["messages"] if m["role"] == "user"))


def _proposes(proposal: dict[str, Any] | None) -> Callable[[dict[str, Any]], web.Response]:
    """A model that proposes this. Unless it says otherwise, the first and last messages show it."""

    def reply(body: dict[str, Any]) -> web.Response:
        numbers = [int(n) for n in re.findall(r'^\{"message": (\d+)', sent(body), re.MULTILINE)]
        cited = {"messages": [numbers[0], numbers[-1]]}
        text = json.dumps({"proposal": proposal and cited | proposal})
        return says(f"```json\n{text}\n```")(body)

    return reply


async def review(world: _World, proposal: dict[str, Any] | None) -> dict[str, Any]:
    """One review from the check to its end, whose model answers this. Returns what it was sent."""
    [run] = await check(world)
    world.called.clear()
    world.reply[0] = _proposes(proposal)
    assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
    ended = await world.status(run)
    assert ended["status"] == "completed", ended
    [body] = world.called
    return body


async def listed(world: _World, thread: str) -> list[dict[str, Any]]:
    reply = await world.client.get(f"{world.prefix}/threads/{thread}/skill-proposals")
    assert reply.status_code == 200, reply.text
    return list(reply.json()["proposals"])


async def proposed(world: _World, proposal: dict[str, Any] = FIXED) -> dict[str, Any]:
    """What waits in a conversation after its review answered this."""
    thread = await talk(world)
    await quiet(world)
    await review(world, proposal)
    [waiting] = [one for one in await listed(world, thread) if one["status"] == "waiting"]
    return waiting


async def answer(world: _World, proposal: str, action: str, **body: object) -> Any:
    path = f"{world.prefix}/skill-proposals/{proposal}/{action}"
    return await world.client.post(path, json=body if action == "decision" else None)


async def apply(world: _World, proposal: dict[str, Any], **edited: str) -> dict[str, Any]:
    reply = await answer(
        world, proposal["id"], "decision", approved=True, **(proposal["values"] | edited)
    )
    assert reply.status_code == 200, reply.text
    return dict(reply.json())
