"""Where a quiet routine speaks, from the API to what the model is sent, against real PostgreSQL."""

import json
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _World, _world

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.push.jobs import PushQueue
from drover.push.service import Devices
from drover.worker.execute import Runner
from drover.worker.routines import QUIET_INSTRUCTIONS, review_excerpt
from drover.worker.runtime import Runtime

REPORT = "Three trail bookings need an answer."
ASIDE = "I will look at the bookings first."


def _says(text: str) -> web.Response:
    return _chunks({"role": "assistant", "content": text}, "stop")


def _calls_a_tool(text: str = "") -> web.Response:
    call = {
        "index": 0,
        "id": "call-1",
        "type": "function",
        "function": {"name": "tool_result_read", "arguments": '{"id":"absent"}'},
    }
    return _chunks({"role": "assistant", "content": text, "tool_calls": [call]}, "tool_calls")


def _is_check(body: dict[str, Any]) -> bool:
    return any(
        m["role"] == "system" and QUIET_INSTRUCTIONS.splitlines()[0] in m["content"]
        for m in body["messages"]
    )


async def _routine(world: _World, mode: str = "only_when_needed") -> str:
    made = await world.client.post(
        f"{world.prefix}/bots/{world.bot}/schedules",
        json={
            "cron": "0 9 * * *",
            "timeZone": "UTC",
            "prompt": "Check the trail bookings.",
            "threadMode": mode,
            "enabled": True,
        },
    )
    assert made.status_code in (200, 201), made.text
    return str(made.json()["id"])


async def _check(world: _World, routine: str) -> tuple[UUID, UUID, PushQueue]:
    """Runs the routine once. Its own conversation, its run, and what it wanted pushed."""
    once = await world.client.post(f"{world.prefix}/bots/{world.bot}/schedules/{routine}/run-once")
    assert once.status_code in (200, 202), once.text
    push = PushQueue(world.pool, None)
    assert await Runner(world.pool, Runtime(world.pool, world.vault).execute, push=push).run_one()
    return UUID(once.json()["threadId"]), UUID(once.json()["runId"]), push


async def _main(world: _World) -> str:
    made = await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")
    return str(made.json()["id"])


async def _listed(world: _World) -> dict[str, dict[str, Any]]:
    listed = (await world.client.get(f"{world.prefix}/threads")).json()
    return {chat["id"]: chat for chat in listed}


@pytest.mark.parametrize("mode", ["only_when_needed", "daily_review"])
async def test_a_report_is_a_message_in_the_main_chat_and_the_check_stays_hidden(
    database: asyncpg.Connection, app_pool: DatabasePool, mode: str
) -> None:
    async with _world(database, app_pool) as world:
        world.reply[0] = lambda body: _says(REPORT)
        check, run, push = await _check(world, await _routine(world, mode))

        # The bot had no main chat yet, so the report made it.
        main = await database.fetchrow("SELECT id,owner_user_id FROM threads WHERE is_main")
        assert main is not None
        listed = await _listed(world)
        assert list(listed) == [str(main["id"])], "no side chat appears"
        assert listed[str(main["id"])]["attention"]["hasNew"] is True
        said = await database.fetch("SELECT * FROM messages WHERE thread_id=$1", main["id"])
        assert [(m["role"], json.loads(m["parts"])) for m in said] == [
            ("assistant", [{"type": "text", "text": REPORT}])
        ]
        assert said[0]["schedule_id"] is not None and said[0]["run_id"] is None
        assert said[0]["model"] == "local-test" and not said[0]["tainted"]
        assert await database.fetchval("SELECT archived_at FROM threads WHERE id=$1", check)

        wake = push.pending.get_nowait()
        assert (wake.kind, wake.claim.thread) == ("run.finished", main["id"])
        text = await Devices(app_pool, main["owner_user_id"]).wake_text(
            world.space, wake.kind, wake.claim.thread, True, run
        )
        assert text is not None and text["replyText"] == REPORT and text["isMain"] is True


async def test_only_the_final_reply_is_posted(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        world.reply[0] = lambda body: (
            _says(REPORT)
            if any(m["role"] == "tool" for m in body["messages"])
            else _calls_a_tool(ASIDE)
        )
        await _check(world, await _routine(world))
        parts = await database.fetch(
            "SELECT parts FROM messages WHERE thread_id=$1::uuid", await _main(world)
        )
        assert [json.loads(p["parts"]) for p in parts] == [[{"type": "text", "text": REPORT}]]


async def test_nothing_to_report_changes_no_chat_and_wakes_no_device(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        main = await _main(world)
        world.reply[0] = lambda body: _says("NO_RESPONSE")
        check, run, push = await _check(world, await _routine(world))
        assert (await world.status(run))["status"] == "completed"
        assert push.pending.empty()
        assert (
            await database.fetchval(
                "SELECT count(*) FROM messages WHERE role='assistant' OR thread_id=$1::uuid", main
            )
            == 0
        )
        assert await database.fetchval("SELECT archived_at FROM threads WHERE id=$1", check)


async def test_a_failure_opens_the_checks_own_chat(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        main = await _main(world)
        world.reply[0] = lambda body: web.json_response({"error": {"message": "No"}}, status=401)
        check, run, push = await _check(world, await _routine(world))
        assert (await world.status(run))["status"] == "failed"
        assert (await _listed(world))[str(check)]["attention"]["failed"] is True
        wake = push.pending.get_nowait()
        assert (wake.kind, wake.claim.thread) == ("run.failed", check)
        assert not await database.fetchval(
            "SELECT count(*) FROM messages WHERE thread_id=$1::uuid", main
        )


async def _file(database: asyncpg.Connection, thread: UUID) -> None:
    await database.execute(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
           created_by_bot_id,thread_id,created_at)
           SELECT $1,space_id,audience_user_id,$2,'bookings.csv','text/csv',4,$3,bot_id,id,now()
           FROM threads WHERE id=$4""",
        uuid4(),
        uuid4().hex,
        "d" * 64,
        thread,
    )


async def _page(database: asyncpg.Connection, thread: UUID) -> None:
    await database.execute(
        """INSERT INTO outputs(space_id,id,audience_user_id,thread_id,bot_id,name,title,kind)
           SELECT space_id,$1,audience_user_id,id,bot_id,'bookings','Bookings','markdown'
           FROM threads WHERE id=$2""",
        uuid4(),
        thread,
    )


async def _card(database: asyncpg.Connection, thread: UUID) -> None:
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
           tool_definition_hash,arguments,model_call_id,status,is_error)
           SELECT $1,r.space_id,h.audience_user_id,r.id,h.id,t.id,'conversation.show',
                  t.definition_hash,'{}'::jsonb,'card-1','completed',false
           FROM runs r JOIN threads h ON h.id=r.thread_id
           JOIN tools t ON t.name='conversation.show' WHERE h.id=$2""",
        uuid4(),
        thread,
    )


async def _opened(database: asyncpg.Connection, thread: UUID) -> None:
    # As a wait for a person leaves it.
    await database.execute("UPDATE threads SET archived_at=NULL WHERE id=$1", thread)


@pytest.mark.parametrize("leave", [_file, _page, _card, _opened])
async def test_a_check_with_something_of_its_own_keeps_its_reply(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    leave: Callable[[asyncpg.Connection, UUID], Awaitable[None]],
) -> None:
    async with _world(database, app_pool) as world:
        main = await _main(world)

        async def reply(body: dict[str, Any]) -> web.Response:
            await leave(
                database,
                await database.fetchval("SELECT id FROM threads WHERE origin='routine_check'"),
            )
            return _says(REPORT)

        world.reply[0] = reply
        check, _, push = await _check(world, await _routine(world))
        assert (await _listed(world))[str(check)]["attention"]["hasNew"] is True
        assert push.pending.get_nowait().claim.thread == check
        assert not await database.fetchval(
            "SELECT count(*) FROM messages WHERE thread_id=$1::uuid", main
        )


@pytest.mark.parametrize("tainted", [True, False])
async def test_a_report_keeps_its_taint_for_the_run_that_reads_it(
    database: asyncpg.Connection, app_pool: DatabasePool, tainted: bool
) -> None:
    async with _world(database, app_pool) as world:

        async def reply(body: dict[str, Any]) -> web.Response:
            await database.execute("UPDATE runs SET tainted=$1", tainted)
            return _says(REPORT)

        world.reply[0] = reply
        await _check(world, await _routine(world))
        world.reply[0] = lambda body: _says("Done")
        run = await world.run(await _main(world), "Which one is first?")
        assert {"role": "assistant", "content": REPORT} in [
            {"role": m["role"], "content": m["content"]} for m in world.called[-1]["messages"]
        ]
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run) is tainted


async def test_a_report_during_a_run_never_parts_a_call_from_its_result(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        main, routine = await _main(world), await _routine(world)

        async def reply(body: dict[str, Any]) -> web.Response:
            if _is_check(body):
                return _says(REPORT)
            if not any(m["role"] == "tool" for m in body["messages"]):
                return _calls_a_tool()
            if body["messages"][-1]["role"] == "tool":
                await _check(world, routine)
            return _says("Done")

        world.reply[0] = reply
        first = await world.run(main, "Look it up.")
        assert (await world.status(first))["status"] == "completed"
        stored = await database.fetch(
            "SELECT role,run_id FROM messages WHERE thread_id=$1::uuid ORDER BY position", main
        )
        assert [(m["role"], m["run_id"] == first) for m in stored] == [
            ("user", False),
            ("assistant", True),
            ("assistant", False),
            ("tool", True),
            ("assistant", True),
        ], "the report landed between the call and its result"

        await world.run(main, "Thanks.")
        sent = world.called[-1]["messages"]
        assert [m["role"] for m in sent if m["role"] != "system"] == [
            "user",
            "assistant",
            "tool",
            "assistant",
            "assistant",
            "user",
        ]
        assert [m["content"] for m in sent if m["role"] == "assistant"][1:] == [REPORT, "Done"]


async def test_a_report_goes_only_to_the_person_the_check_ran_for(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        owner = await database.fetchval("SELECT id FROM users")
        other, theirs = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO users SELECT (jsonb_populate_record(u,jsonb_build_object('id',$1::text,
                 'email',$2::text,'normalized_email',upper($2::text),
                 'user_name',$2::text,'normalized_user_name',upper($2::text)))).* FROM users u""",
            str(other),
            f"{other}@example.test",
        )
        await database.execute(
            """INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')""",
            uuid4(),
            world.space,
            other,
        )
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,is_main)
               VALUES($1,$2,$3,$4::uuid,$3,'chat',true)""",
            theirs,
            world.space,
            other,
            world.bot,
        )
        world.reply[0] = lambda body: _says(REPORT)
        await _check(world, await _routine(world))
        reports = await database.fetch(
            """SELECT m.audience_user_id,t.owner_user_id FROM messages m JOIN threads t ON t.id=m.thread_id
               WHERE t.is_main"""
        )
        assert [tuple(row) for row in reports] == [(owner, owner)]


async def test_a_daily_review_does_not_read_a_report_as_conversation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await world.run(await _main(world), "I still need to choose a trail.")
        world.reply[0] = lambda body: _says(REPORT)
        _, run, _ = await _check(world, await _routine(world))
        user = await database.fetchval("SELECT id FROM users")
        async with TenantScope(app_pool.raw_pool, TenantContext(world.space, user)).begin() as work:
            row = await work.connection.fetchrow("SELECT * FROM runs WHERE id=$1", run)
            assert row is not None
            now = await work.connection.fetchval("SELECT now()")
            excerpt, _ = await review_excerpt(work, row, now)
        assert [entry["text"] for entry in json.loads(excerpt)] == [
            "I still need to choose a trail.",
            "Done",
        ]
