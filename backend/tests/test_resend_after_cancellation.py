import asyncio
from typing import Any
from uuid import UUID

import asyncpg
from aiohttp import web
from test_run_shaping_postgres import _chunks, _world
from test_run_stream import Timers

from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


async def test_a_send_immediately_after_cancel_gets_a_reply(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    first_call = asyncio.Event()
    let_first_call_return = asyncio.Event()
    timers = Timers()

    async def reply(body: dict[str, Any]) -> web.Response:
        if "First request." in str(body["messages"]) and "Follow-up request." not in str(
            body["messages"]
        ):
            first_call.set()
            await let_first_call_return.wait()
            return _chunks({"role": "assistant", "content": "Cancelled reply."}, "stop")
        assert "Follow-up request." in str(body["messages"])
        return _chunks({"role": "assistant", "content": "Follow-up reply."}, "stop")

    async with _world(database, app_pool) as world:
        await database.execute("UPDATE bots SET suggest_rules=false WHERE id=$1", UUID(world.bot))
        world.reply[0] = reply
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        messages = f"{world.prefix}/threads/{thread}/messages"
        sent = await world.client.post(messages, json={"text": "First request."})
        assert sent.status_code == 202, sent.text
        run = UUID(sent.json()["run"]["id"])
        worker = Runner(app_pool, Runtime(app_pool, world.vault).execute, sleep=timers.sleep)

        try:
            async with asyncio.timeout(15), asyncio.TaskGroup() as jobs:
                running = jobs.create_task(worker.run_one())
                await first_call.wait()
                stopped = await world.client.post(f"{world.prefix}/runs/{run}/cancel")
                assert stopped.status_code == 200, stopped.text
                assert stopped.json()["status"] == "running"

                follow_up = await world.client.post(messages, json={"text": "Follow-up request."})
                assert follow_up.status_code == 202, follow_up.text
                assert follow_up.json()["run"]["id"] == str(run)
                message = UUID(follow_up.json()["message"]["id"])
                assert (
                    await database.fetchval("SELECT position FROM messages WHERE id=$1", message)
                    is None
                )

                await timers.asked(worker.options.watch_interval)
                timers.fire(worker.options.watch_interval)
                assert await running
                assert await worker.run_one()
        finally:
            let_first_call_return.set()

        rows = await database.fetch(
            """SELECT id,status,status_reason,trigger_message_id FROM runs
               WHERE thread_id=$1 ORDER BY id""",
            UUID(thread),
        )
        assert [(row["status"], row["status_reason"]) for row in rows] == [
            ("cancelled", "cancelled_by_user"),
            ("completed", None),
        ]
        assert rows[0]["id"] == run and rows[1]["trigger_message_id"] == message
        assert (
            await database.fetchval(
                "SELECT count(*) FROM run_events WHERE run_id=$1 AND type='run.cancelled'", run
            )
            == 1
        )
        assert (
            await database.fetchval(
                """SELECT parts->0->>'text' FROM messages
               WHERE run_id=$1 AND role='assistant'""",
                rows[1]["id"],
            )
            == "Follow-up reply."
        )
