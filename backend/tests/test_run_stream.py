"""Model text is coalesced into bounded events, in the order things happened.

Ported from the reference run engine's writer: a chunk is written at 512 UTF-16 code
units or 100 ms, whichever comes first, and always before any other event. The first
words of a part are written at once, so a test about a chunk has some said before it.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from stored_replies import stores_replies

from drover.agents.events import (
    AgentEvent,
    ReasoningDelta,
    RunFinished,
    TextDelta,
    UsageRecorded,
)
from drover.data import DatabasePool, TenantContext, TenantScope, TenantScopeError, TenantWork
from drover.worker import stream as stream_module
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, LeaseLost, announce, append, claim_next, write_event
from drover.worker.options import RunOptions
from drover.worker.stream import RunStream, utf16_units


@dataclass(frozen=True, slots=True)
class Seed:
    space: UUID
    user: UUID
    bot: UUID
    runs: tuple[UUID, ...]


async def seed_runs(database: asyncpg.Connection, count: int = 1, *, notify: bool = False) -> Seed:
    """One space, person and bot, and ``count`` queued root runs, each in a thread of its own."""
    space, user, bot, model = uuid4(), uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2,$3,$2,$3,true,$4,$4,false,false,false,0)""",
        user,
        f"{user.hex}@runs.test",
        f"{user.hex}@runs.test".upper(),
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug,settings) VALUES($1,'shared','Runs',$2,'{}')",
        space,
        f"runs-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','scripted','ready')""",
        model,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Worker','worker','','',$3,'scripted','none','active',0,$4)""",
        bot,
        space,
        model,
        user,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    seed = Seed(space, user, bot, ())
    return replace(
        seed, runs=tuple([await queue_run(database, seed, notify=notify) for _ in range(count)])
    )


async def queue_run(database: asyncpg.Connection, seed: Seed, *, notify: bool = False) -> UUID:
    thread, run = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        thread,
        seed.space,
        seed.user,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
           status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'queued',false,0,0)""",
        run,
        seed.space,
        thread,
        seed.bot,
        seed.user,
    )
    if notify:
        await database.execute("SELECT pg_notify('drover_runs','')")
    return run


async def add_child(database: asyncpg.Connection, seed: Seed, root: Claim) -> Claim:
    """A running child of ``root``, held by the same worker."""
    child_run, child_thread = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'delegation',now())""",
        child_thread,
        seed.space,
        seed.user,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,parent_run_id,
           root_run_id,depth,status,tainted,attempt,lease_owner,lease_expires_at,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'delegation',$6,$6,1,'running',false,$7,$8,now()+interval '45 seconds',0)""",
        child_run,
        seed.space,
        child_thread,
        seed.bot,
        seed.user,
        root.run,
        root.attempt,
        root.owner,
    )
    return replace(root, run=child_run, thread=child_thread, root=root.run)


async def events(database: asyncpg.Connection, run: UUID) -> list[tuple[str, dict[str, object]]]:
    rows = await database.fetch(
        "SELECT seq,type,data FROM run_events WHERE root_run_id=$1 ORDER BY seq", run
    )
    assert [row["seq"] for row in rows] == list(range(1, len(rows) + 1))
    return [(row["type"], json.loads(row["data"])) for row in rows]


def deltas(found: list[tuple[str, dict[str, object]]]) -> list[str]:
    return [str(data["text"]) for kind, data in found if kind == "message.delta"]


class Timers:
    """Sleeps that end when the test says so. No test waits on the wall clock."""

    def __init__(self) -> None:
        self.waiting: list[tuple[float, asyncio.Future[None]]] = []
        self._asked = asyncio.Event()

    async def sleep(self, seconds: float) -> None:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.waiting.append((seconds, future))
        self._asked.set()
        await future

    async def asked(self, seconds: float) -> None:
        """Return once something sleeps for ``seconds``."""
        while not self.pending(seconds):
            self._asked.clear()
            await self._asked.wait()

    def pending(self, seconds: float) -> int:
        return sum(1 for wait, future in self.waiting if wait == seconds and not future.done())

    def fire(self, seconds: float) -> None:
        for wait, future in self.waiting:
            if wait == seconds and not future.done():
                future.set_result(None)


async def until(condition: Callable[[], Awaitable[bool]]) -> None:
    """Let the loop run until ``condition`` holds. Each check is a database round trip."""
    for _ in range(2000):
        if await condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("The expected state was not reached")


def scripted(*steps: AgentEvent) -> Callable[[Claim], AsyncIterator[AgentEvent]]:
    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        for step in steps:
            yield step

    return stores_replies(execute)


def test_utf16_units_count_like_the_reference() -> None:
    assert utf16_units("") == 0
    assert utf16_units("word ") == 5
    assert utf16_units("né") == 2
    assert utf16_units("\U0001f600") == 2
    assert utf16_units("a\U0001f600b") == 4


async def test_many_small_deltas_are_stored_as_chunks_of_the_size_limit(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()
    script = scripted(*(TextDelta("word ", None) for _ in range(400)), RunFinished("completed"))

    assert await Runner(app_pool, script, sleep=timers.sleep).run_one()

    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found if kind != "message.delta"] == [
        "run.started",
        "step.started",
        "message.completed",
        "run.completed",
    ]
    # The first piece is shown at once. 103 pieces of five characters are then the first to reach
    # 512; the rest goes with the message.
    assert [len(text) for text in deltas(found)] == [5, 515, 515, 515, 450]
    assert "".join(deltas(found)) == "word " * 400
    step = found[1][1]
    assert all(
        data["messageId"] == step["messageId"] and data["partIndex"] == 0 and data["kind"] == "text"
        for kind, data in found
        if kind == "message.delta"
    )
    assert [kind for kind, _ in found][-3:] == [
        "message.delta",
        "message.completed",
        "run.completed",
    ]
    completed = found[-2][1]["message"]
    assert isinstance(completed, dict)
    assert completed["id"] == step["messageId"]
    assert [(part["kind"], part["text"]) for part in completed["parts"]] == [
        ("text", "word " * 400)
    ]
    assert await database.fetchval(
        "SELECT last_event_seq FROM runs WHERE id=$1", seed.runs[0]
    ) == len(found)


async def test_the_size_limit_counts_utf16_code_units(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    script = scripted(
        TextDelta("Hi", None),
        *(TextDelta("\U0001f600", None) for _ in range(300)),
        RunFinished("completed"),
    )

    assert await Runner(app_pool, script, sleep=Timers().sleep).run_one()

    # An emoji is two code units, so 256 of them fill a chunk, as in the reference.
    assert [len(text) for text in deltas(await events(database, seed.runs[0]))] == [2, 256, 44]


async def test_a_chunk_is_written_when_the_flush_interval_passes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()

    async def stored() -> bool:
        found = await database.fetchval(
            "SELECT count(*) FROM run_events WHERE type='message.delta'"
        )
        return bool(found > 1)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("So: ", None)
        yield TextDelta("Hel", None)
        yield TextDelta("lo", None)
        assert not await stored()
        assert timers.pending(0.1) == 1, "one timer per chunk, started with its first piece"
        timers.fire(0.1)
        await until(stored)
        yield TextDelta(" there", None)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()

    assert deltas(await events(database, seed.runs[0])) == ["So: ", "Hello", " there"]


async def test_the_first_words_of_a_step_are_written_with_its_start(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("Hel", None)
        rows = await database.fetch(
            """SELECT type,xmin::text AS writer FROM run_events
               WHERE type IN ('step.started','message.delta') ORDER BY seq"""
        )
        assert [row["type"] for row in rows] == ["step.started", "message.delta"]
        assert rows[0]["writer"] == rows[1]["writer"], "one transaction wrote both"
        yield TextDelta("lo", None)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()

    assert deltas(await events(database, seed.runs[0])) == ["Hel", "lo"]


async def test_the_first_words_of_a_later_part_do_not_wait_for_the_flush_interval(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()

    async def shown(count: int) -> bool:
        found = await database.fetchval(
            "SELECT count(*) FROM run_events WHERE type='message.delta'"
        )
        return bool(found == count)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield ReasoningDelta("Hm.", None)
        yield TextDelta("It", None)
        await until(lambda: shown(2))
        assert not timers.pending(0.1), "nothing waited for the interval"
        yield TextDelta(" is", None)
        assert await shown(2), "the rest of the part is batched"
        assert timers.pending(0.1) == 1
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()

    found = await events(database, seed.runs[0])
    assert [
        (data["kind"], data["partIndex"], data["text"])
        for kind, data in found
        if kind == "message.delta"
    ] == [("reasoning", 0, "Hm."), ("text", 1, "It"), ("text", 1, " is")]


async def test_the_first_words_of_a_part_that_could_not_be_written_are_tried_again(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    timers = Timers()
    stream = RunStream(app_pool, sleep=timers.sleep)
    claim = replace(claimed, stream=stream)
    failing = True

    async def write(*args: Any) -> None:
        if failing:
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")
        await write_event(*args)

    monkeypatch.setattr(stream_module, "write_event", write)

    async def stored() -> bool:
        return bool(
            await database.fetchval("SELECT count(*) FROM run_events WHERE type='message.delta'")
        )

    try:
        async with asyncio.timeout(30):
            message = uuid4()
            await stream.delta(claim, message, 1, "text", "ke", at_once=True)
            await timers.asked(0.1)
            await stream.delta(claim, message, 1, "text", "pt")
            timers.fire(0.1)
            await timers.asked(0.2)
            failing = False
            timers.fire(0.2)
            await until(stored)
    finally:
        await stream.aclose()

    assert deltas(await events(database, claim.run)) == ["kept"]


async def test_first_words_that_were_rolled_back_leave_no_half_behind(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    claim = replace(claimed, stream=stream)
    message = uuid4()
    try:
        async with claim.begin(app_pool) as work:
            await stream.first(work, claim, message, 0, "text", "lost " + HALF)
            # Left without a commit.
        async with claim.begin(app_pool) as work:
            await stream.first(work, claim, message, 0, "text", "kept " + HALF)
            await work.commit()
        await stream.delta(claim, message, 0, "text", OTHER)
        async with claim.begin(app_pool) as work:
            await append(work, claim, "usage.recorded", {"step": 1})
            await work.commit()
    finally:
        await stream.aclose()

    assert deltas(await events(database, claim.run)) == ["kept ", "\U0001f600"]


async def test_a_timed_flush_that_fails_is_tried_again_after_a_growing_wait(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    timers = Timers()
    stream = RunStream(app_pool, sleep=timers.sleep)
    claim = replace(claimed, stream=stream)
    failing = True

    async def write(*args: Any) -> None:
        if failing:
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")
        await write_event(*args)

    monkeypatch.setattr(stream_module, "write_event", write)

    async def stored() -> bool:
        return bool(
            await database.fetchval("SELECT count(*) FROM run_events WHERE type='message.delta'")
        )

    try:
        async with asyncio.timeout(10):
            await stream.delta(claim, uuid4(), 0, "text", "kept")
            for wait in (0.1, 0.2, 0.4, 0.8, 1.6, 3.2, 5.0, 5.0):
                await timers.asked(wait)
                assert sum(not future.done() for _, future in timers.waiting) == 1
                timers.fire(wait)
            await timers.asked(5.0)
            failing = False
            timers.fire(5.0)
            await until(stored)
    finally:
        await stream.aclose()

    assert deltas(await events(database, claim.run)) == ["kept"]


async def test_a_timed_flush_the_database_refuses_for_good_is_not_tried_again(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    timers = Timers()
    stream = RunStream(app_pool, sleep=timers.sleep)
    claim = replace(claimed, stream=stream)
    refused = asyncio.Event()

    async def write(work: TenantWork, *_: Any) -> None:
        refused.set()
        await work.connection.fetchval("SELECT 'text'::jsonb")

    monkeypatch.setattr(stream_module, "write_event", write)
    try:
        async with asyncio.timeout(10):
            await stream.delta(claim, uuid4(), 0, "text", "refused")
            await timers.asked(0.1)
            [timer] = stream._timers
            timers.fire(0.1)
            await refused.wait()
            await asyncio.wait(
                {timer, asyncio.create_task(timers.asked(0.2))}, return_when="FIRST_COMPLETED"
            )
            assert timer.done() and not timers.pending(0.2)
            # The text is still owed: the run's next write meets the error and fails the run.
            with pytest.raises(asyncpg.InvalidTextRepresentationError):
                async with claim.begin(app_pool) as work:
                    await append(work, claim, "step.started", {})
    finally:
        await stream.aclose()


@pytest.mark.parametrize("text", ["one\0two", "one\ud83dtwo"], ids=["nul", "surrogate"])
async def test_text_the_database_cannot_hold_is_streamed_and_stored_with_a_replacement(
    database: asyncpg.Connection, app_pool: DatabasePool, text: str
) -> None:
    seed = await seed_runs(database)

    assert await Runner(
        app_pool,
        scripted(TextDelta(text, None), RunFinished("completed")),
        sleep=Timers().sleep,
    ).run_one()

    row = await database.fetchrow("SELECT status,error FROM runs WHERE id=$1", seed.runs[0])
    assert row and (row["status"], row["error"]) == ("completed", None)
    assert deltas(await events(database, seed.runs[0])) == ["one\ufffdtwo"]
    stored = await database.fetchval("SELECT parts FROM messages WHERE role='assistant'")
    assert [part["text"] for part in json.loads(stored)] == ["one\ufffdtwo"]


async def test_an_emoji_sent_in_two_halves_is_kept_whole(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    script = scripted(
        TextDelta("\ud83d", None), TextDelta("\ude00", None), RunFinished("completed")
    )

    assert await Runner(app_pool, script, sleep=Timers().sleep).run_one()

    assert deltas(await events(database, seed.runs[0])) == ["\U0001f600"]
    stored = await database.fetchval("SELECT parts FROM messages WHERE role='assistant'")
    assert [part["text"] for part in json.loads(stored)] == ["\U0001f600"]


HALF, OTHER = "\ud83d", "\ude00"


async def test_an_emoji_cut_by_the_size_limit_is_shown_whole(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    script = scripted(
        TextDelta("a" * 511 + HALF, None), TextDelta(OTHER + " b", None), RunFinished("completed")
    )

    assert await Runner(app_pool, script, sleep=Timers().sleep).run_one()

    assert deltas(await events(database, seed.runs[0])) == ["a" * 511, "\U0001f600 b"]
    stored = await database.fetchval("SELECT parts FROM messages WHERE role='assistant'")
    assert [part["text"] for part in json.loads(stored)] == ["a" * 511 + "\U0001f600 b"]


async def test_an_emoji_cut_by_the_flush_interval_is_shown_whole(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()

    async def stored() -> bool:
        found = await database.fetchval(
            "SELECT count(*) FROM run_events WHERE type='message.delta'"
        )
        return bool(found > 1)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("So: ", None)
        yield TextDelta("Hi " + HALF, None)
        await timers.asked(0.1)
        timers.fire(0.1)
        await until(stored)
        yield TextDelta(OTHER, None)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()

    assert deltas(await events(database, seed.runs[0])) == ["So: ", "Hi ", "\U0001f600"]


@pytest.mark.parametrize("then", ["another part", "the end"])
async def test_half_an_emoji_whose_part_ends_without_the_rest_is_shown_as_a_replacement(
    database: asyncpg.Connection, app_pool: DatabasePool, then: str
) -> None:
    seed = await seed_runs(database)
    more = [ReasoningDelta("Hm.", None)] if then == "another part" else []
    script = scripted(TextDelta("a" * 511 + HALF, None), *more, RunFinished("completed"))

    assert await Runner(app_pool, script, sleep=Timers().sleep).run_one()

    found = await events(database, seed.runs[0])
    assert deltas(found) == ["a" * 511, "\ufffd", *(event.text for event in more)]
    assert [data["partIndex"] for kind, data in found if kind == "message.delta"] == [
        0,
        0,
        *(1 for _ in more),
    ]
    assert [kind for kind, _ in found][-2:] == ["message.completed", "run.completed"]


async def test_an_emoji_is_shown_whole_when_another_run_of_the_tree_writes_between_its_halves(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    root = replace(claimed, stream=stream)
    child = await add_child(database, seed, root)
    first, second = uuid4(), uuid4()
    try:
        await stream.delta(child, first, 0, "text", "one " + HALF)
        await stream.delta(root, second, 0, "text", "root" + HALF)
        await stream.delta(child, first, 0, "text", OTHER + " two " + HALF)
        async with root.begin(app_pool) as work:
            await append(work, root, "usage.recorded", {"step": 1})
            # Left without a commit: all it carried is still owed.
        async with root.begin(app_pool) as work:
            await append(work, root, "usage.recorded", {"step": 1})
            await work.commit()
        await stream.delta(child, first, 0, "text", OTHER)
        async with child.begin(app_pool) as work:
            await append(work, child, "usage.recorded", {"step": 1})
            await work.commit()
    finally:
        await stream.aclose()

    found = await events(database, root.run)
    assert deltas(found) == ["one ", "root", "\ufffd", "\U0001f600 two ", "\U0001f600"]


async def test_buffered_text_is_written_before_any_other_event_and_a_new_kind_starts_a_part(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        yield ReasoningDelta("Hm. ", None)
        yield ReasoningDelta("Think", None)
        yield ReasoningDelta("ing", None)
        yield TextDelta("It is ", None)
        # A tool call's events are written by the governor in a transaction of the claim.
        async with claim.begin(app_pool) as work:
            await append(work, claim, "tool.requested", {"toolCallId": "c1"})
            await work.commit()
        yield TextDelta("42", None)
        yield UsageRecorded(10, 5, 0, 0)
        yield TextDelta(".", None)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=Timers().sleep).run_one()

    found = await events(database, seed.runs[0])
    assert [
        (kind, data.get("kind"), data.get("partIndex"), data.get("text"))
        if kind == "message.delta"
        else kind
        for kind, data in found
    ] == [
        "run.started",
        "step.started",
        ("message.delta", "reasoning", 0, "Hm. "),
        ("message.delta", "reasoning", 0, "Thinking"),
        ("message.delta", "text", 1, "It is "),
        "tool.requested",
        # A call's usage is recorded with its reply when the call returns, as the reference's
        # order has it (step.started, tool.requested, usage.recorded, message.completed).
        ("message.delta", "text", 1, "42."),
        "usage.recorded",
        "message.completed",
        "run.completed",
    ]


async def test_cancelling_a_streaming_run_writes_the_buffered_text_before_run_cancelled(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()
    streaming = asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        yield TextDelta("Once", None)
        yield TextDelta(" upon", None)
        await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", claim.run)
        streaming.set()
        await asyncio.Event().wait()
        yield RunFinished("completed")

    running = asyncio.create_task(
        Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()
    )
    await streaming.wait()
    timers.fire(1.0)
    assert await running

    found = await events(database, seed.runs[0])
    # RunEngineTests.Cancel_during_streaming_stops_the_run_within_two_seconds_and_writes_run_cancelled:
    # the step the stop cut off is discarded before run.cancelled (RunSession.CloseOpenWork).
    assert [kind for kind, _ in found] == [
        "run.started",
        "step.started",
        "message.delta",
        "message.delta",
        "step.discarded",
        "run.cancelled",
    ]
    assert deltas(found) == ["Once", " upon"]
    assert await database.fetchval("SELECT status FROM runs") == "cancelled"


async def test_a_failing_model_keeps_the_text_it_streamed_before_the_step_is_discarded(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("Par", None)
        yield TextDelta("tial", None)
        raise RuntimeError("synthetic provider failure")

    assert await Runner(app_pool, stores_replies(execute), sleep=Timers().sleep).run_one()

    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == [
        "run.started",
        "step.started",
        "message.delta",
        "message.delta",
        "step.discarded",
        "run.failed",
    ]
    assert deltas(found) == ["Par", "tial"]


async def test_a_run_taken_over_writes_nothing_more(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()
    streaming = asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        yield TextDelta("Fresh", None)
        yield TextDelta("Stale", None)
        await database.execute(
            "UPDATE runs SET lease_owner='another-worker',attempt=attempt+1 WHERE id=$1", claim.run
        )
        streaming.set()
        await asyncio.Event().wait()
        yield RunFinished("completed")

    running = asyncio.create_task(
        Runner(app_pool, stores_replies(execute), sleep=timers.sleep).run_one()
    )
    await streaming.wait()
    timers.fire(0.1)
    timers.fire(1.0)
    with pytest.raises(LeaseLost):
        await running

    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == ["run.started", "step.started", "message.delta"]
    assert deltas(found) == ["Fresh"]
    row = await database.fetchrow("SELECT status,lease_owner,attempt FROM runs")
    assert row and tuple(row) == ("running", "another-worker", 1)


async def test_a_chunk_carried_by_a_transaction_that_rolls_back_is_written_by_the_next(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed and claimed.run == seed.runs[0]
    stream = RunStream(app_pool, sleep=Timers().sleep)
    claim = replace(claimed, stream=stream)
    message = uuid4()
    try:
        await stream.delta(claim, message, 0, "text", "kept")
        async with claim.begin(app_pool) as work:
            await append(work, claim, "usage.recorded", {"step": 1})
            # Left without a commit: the event and the chunk it carried are both undone.
        assert await events(database, claim.run) == []
        await stream.delta(claim, message, 0, "text", " whole")
        async with claim.begin(app_pool) as work:
            await append(work, claim, "usage.recorded", {"step": 1})
            await append(work, claim, "usage.recorded", {"step": 2})
            await work.commit()
        async with claim.begin(app_pool) as work:
            await append(work, claim, "usage.recorded", {"step": 3})
            await work.commit()
    finally:
        await stream.aclose()

    found = await events(database, claim.run)
    assert [kind for kind, _ in found] == ["message.delta", *["usage.recorded"] * 3]
    assert deltas(found) == ["kept whole"]


@pytest.mark.parametrize(
    "answer",
    [asyncpg.ConnectionDoesNotExistError("connection was closed"), asyncio.CancelledError()],
    ids=lambda answer: type(answer).__name__,
)
async def test_what_a_commit_with_no_answer_may_have_kept_is_not_written_again(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    answer: BaseException,
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    claim = replace(claimed, stream=stream)
    commit, lost = TenantWork.commit, False

    async def unanswered(work: TenantWork) -> None:
        nonlocal lost
        await commit(work)
        if not lost:
            lost = True
            raise answer

    monkeypatch.setattr(TenantWork, "commit", unanswered)
    claim.calls.announce = ("message.completed", {"message": "said"})
    claim.calls.asked.append({"toolCallId": "c1"})
    try:
        await stream.delta(claim, uuid4(), 0, "text", "said")
        with pytest.raises(type(answer)):
            async with claim.begin(app_pool) as work:
                await announce(work, claim)
                await append(work, claim, "usage.recorded", {"step": 1})
                await work.commit()
        async with claim.begin(app_pool) as work:
            await announce(work, claim)
            await append(work, claim, "run.failed", {})
            await work.commit()
    finally:
        await stream.aclose()

    assert [kind for kind, _ in await events(database, claim.run)] == [
        "message.delta",
        "message.completed",
        "tool.requested",
        "usage.recorded",
        "run.failed",
    ]


async def test_what_a_refused_commit_took_is_written_by_the_next(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    await database.execute(
        """CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS
           $$BEGIN RAISE EXCEPTION 'refused as it commits'; END$$;
           CREATE CONSTRAINT TRIGGER refuse AFTER INSERT ON run_events
           DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION refuse()"""
    )
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    claim = replace(claimed, stream=stream)
    claim.calls.announce = ("message.completed", {"message": "said"})
    try:
        await stream.delta(claim, uuid4(), 0, "text", "said")
        with pytest.raises(asyncpg.RaiseError):
            async with claim.begin(app_pool) as work:
                await announce(work, claim)
                await work.commit()
        await database.execute("DROP TRIGGER refuse ON run_events")
        async with claim.begin(app_pool) as work:
            await announce(work, claim)
            await work.commit()
    finally:
        await stream.aclose()

    assert [kind for kind, _ in await events(database, claim.run)] == [
        "message.delta",
        "message.completed",
    ]


async def test_runs_of_one_tree_share_one_writer_and_keep_their_text_apart(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    root = replace(claimed, stream=stream)
    child = await add_child(database, seed, root)
    first, second = uuid4(), uuid4()
    try:
        await stream.delta(child, first, 0, "text", "child ")
        await stream.delta(child, first, 0, "text", "says")
        await stream.delta(root, second, 0, "text", "root says")
        async with root.begin(app_pool) as work:
            await append(work, root, "usage.recorded", {"step": 1})
            await work.commit()
        # A child that ended without its text does not take the tree down with it.
        await stream.delta(child, first, 0, "text", "never stored")
        await database.execute("UPDATE runs SET status='cancelled' WHERE id=$1", child.run)
        async with root.begin(app_pool) as work:
            await append(work, root, "usage.recorded", {"step": 2})
            await work.commit()
    finally:
        await stream.aclose()

    rows = await database.fetch(
        "SELECT run_id,type,data FROM run_events WHERE root_run_id=$1 ORDER BY seq", root.run
    )
    assert [(row["run_id"], row["type"], json.loads(row["data"]).get("text")) for row in rows] == [
        (child.run, "message.delta", "child says"),
        (root.run, "message.delta", "root says"),
        (root.run, "usage.recorded", None),
        (root.run, "usage.recorded", None),
    ]


async def test_an_event_for_a_streaming_run_is_refused_outside_the_claims_transaction(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    stream = RunStream(app_pool, sleep=Timers().sleep)
    claim = replace(claimed, stream=stream)
    try:
        await stream.delta(claim, uuid4(), 0, "text", "pending")
        scope = TenantScope(app_pool.raw_pool, TenantContext(claim.space, claim.user))
        async with scope.begin() as work:
            with pytest.raises(TenantScopeError):
                await append(work, claim, "usage.recorded", {"step": 1})
        # A scope opened inside another fails as it always did, and the writer is still free.
        async with claim.begin(app_pool):
            with pytest.raises(TenantScopeError):
                claim.begin(app_pool)
        async with asyncio.timeout(10), claim.begin(app_pool) as work:
            await append(work, claim, "usage.recorded", {"step": 1})
            await work.commit()
    finally:
        await stream.aclose()
    assert [kind for kind, _ in await events(database, claim.run)] == [
        "message.delta",
        "usage.recorded",
    ]


async def test_closing_the_stream_stops_its_timers_and_drops_what_was_not_written(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    claimed = await claim_next(app_pool)
    assert claimed
    timers = Timers()
    stream = RunStream(app_pool, RunOptions(), sleep=timers.sleep)
    claim = replace(claimed, stream=stream)

    await stream.delta(claim, uuid4(), 0, "text", "lost with the worker")
    await stream.aclose()
    timers.fire(0.1)
    await stream.delta(claim, uuid4(), 0, "text", "ignored")

    assert await events(database, claim.run) == []
    assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
