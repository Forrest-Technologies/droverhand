import asyncio
import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from test_run_shaping_postgres import _world
from test_run_stream import until

from drover.data import DatabasePool
from drover.rules.suggestions import RuleSuggestions, SuggestionAssessment, SuggestionPrompt
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime


async def test_finishing_a_run_and_screening_a_rule_share_one_event_sequence(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    judging, finishing, write = asyncio.Event(), asyncio.Event(), asyncio.Event()
    sentence = "Always ask me before sending email."

    async def judge(prompt: SuggestionPrompt) -> SuggestionAssessment:
        assert prompt.sentences == (sentence,)
        judging.set()
        await write.wait()
        return SuggestionAssessment(
            standing=0.99,
            sentence="s1",
            sentence_probability=0.95,
            self_contained=0.95,
            covered=0.01,
            checkpoint="before_tool",
            checkpoint_probability=0.99,
            effect="ask",
            effect_probability=0.99,
            tool_scope="changes",
            tool_scope_probability=0.99,
        )

    original_finish = Runner._finish

    async def finish(worker: Runner, claim: Claim, *args: Any, **kwargs: Any) -> None:
        finishing.set()
        await write.wait()
        await original_finish(worker, claim, *args, **kwargs)

    monkeypatch.setattr(Runner, "_finish", finish)

    async with _world(database, app_pool) as world:
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        messages = f"{world.prefix}/threads/{thread}/messages"
        sent = await world.client.post(messages, json={"text": sentence})
        assert sent.status_code == 202, sent.text
        run = UUID(sent.json()["run"]["id"])
        message = sent.json()["message"]["id"]
        runtime = Runtime(app_pool, world.vault)
        runtime.suggestions = RuleSuggestions(app_pool, runtime.policy, None, judge)

        async def both_writers_waiting() -> bool:
            waiting: int = await database.fetchval(
                """SELECT count(*) FROM pg_stat_clear_snapshot(), pg_stat_activity
                   WHERE datname=current_database() AND wait_event_type='Lock'
                     AND query LIKE '%FROM runs%'"""
            )
            return waiting == 2

        async with asyncio.timeout(15), asyncio.TaskGroup() as jobs:
            running = jobs.create_task(Runner(app_pool, runtime.execute).run_one())
            await judging.wait()
            (screening,) = runtime.suggestions._tasks
            await finishing.wait()
            # Both writers are ready. Hold the root until both are waiting in PostgreSQL.
            async with database.transaction():
                await database.execute("SELECT id FROM runs WHERE id=$1 FOR UPDATE", run)
                write.set()
                await until(both_writers_waiting)

            assert await running
            suggestion = await screening
            assert suggestion is not None

        assert (await world.status(run))["status"] == "completed"
        log = await database.fetch(
            "SELECT seq,type,data FROM run_events WHERE root_run_id=$1 ORDER BY seq", run
        )
        last = await database.fetchval("SELECT last_event_seq FROM runs WHERE id=$1", run)
        assert [row["seq"] for row in log] == list(range(1, last + 1))
        assert [row["type"] for row in log].count("run.completed") == 1
        assert [json.loads(row["data"]) for row in log if row["type"] == "rule.suggested"] == [
            {"suggestionId": str(suggestion), "messageId": message}
        ]

        stored = await database.fetch(
            "SELECT id FROM rule_suggestions WHERE message_id=$1", UUID(message)
        )
        assert [row["id"] for row in stored] == [suggestion]

        replay = await world.client.get(f"{world.prefix}/runs/{run}/events")
        assert replay.status_code == 200, replay.text
        frames = [frame.splitlines() for frame in replay.text.strip().split("\n\n")]
        assert [(frame[0], frame[1]) for frame in frames] == [
            (f"id: {row['seq']}", f"event: {row['type']}") for row in log
        ]
        projected = await world.client.get(messages)
        assert projected.status_code == 200, projected.text
        cards = [row["suggestion"] for row in projected.json() if row.get("suggestion")]
        assert [(card["id"], card["messageId"], card["sentence"]) for card in cards] == [
            (str(suggestion), message, sentence)
        ]
