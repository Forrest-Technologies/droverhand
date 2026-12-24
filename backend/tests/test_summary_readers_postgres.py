"""A conversation's summary is written only for a reader: the bot, or a person who opens it."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI, Request
from fixed_authentication import FixedAuthentication
from httpx import ASGITransport, AsyncClient
from starlette.responses import JSONResponse
from test_image_tool import _seed

from drover.accounts.credentials import Identity
from drover.agents.history import CanonicalMessage, PostgresCanonicalHistory, TextPart
from drover.agents.sessions import SessionKey
from drover.agents.summary import SummaryAnswer
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.threads.activity import activity_routes
from drover.vault import Vault
from drover.worker import summaries
from drover.worker.ledger import Claim
from drover.worker.options import RunOptions
from drover.worker.summaries import ConversationSummarizer

NOT_SUMMARIZING = ("none", "sliding_window", "tool_results", "truncation")


async def _conversation(
    database: asyncpg.Connection, *, spoken: int = 40, compaction: str = "sliding_window"
) -> Claim:
    """A main conversation whose last run has completed, with this many messages said in it."""
    claim, _, reply, _ = await _seed(database)
    await database.execute("UPDATE threads SET is_main=true WHERE id=$1", claim.thread)
    await database.execute(
        "UPDATE bots SET memory_settings=$2::jsonb WHERE id=$1",
        claim.bot,
        json.dumps({"enabled": True, "compaction": compaction}),
    )
    await database.execute(
        """UPDATE runs SET status='completed',status_reason=NULL,
        lease_owner=NULL,lease_expires_at=NULL,finished_at=now() WHERE id=$1""",
        claim.run,
    )
    await database.execute("DELETE FROM messages WHERE id=$1", reply)
    await _say(database, claim, 1, spoken)
    return claim


async def _say(database: asyncpg.Connection, claim: Claim, first: int, last: int) -> None:
    """Messages from first to last, the run's own reply at the end."""
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_user_id,author_bot_id,run_id,parts)
           SELECT gen_random_uuid(),$1,$2,$3,i,CASE WHEN i=$7 THEN 'assistant' ELSE 'user' END,
                  CASE WHEN i<$7 THEN $2::uuid END,CASE WHEN i=$7 THEN $4::uuid END,
                  CASE WHEN i=$7 THEN $5::uuid END,
                  jsonb_build_array(jsonb_build_object('type','text','text','said '||i))
             FROM generate_series($6::int,$7::int) i""",
        claim.space,
        claim.user,
        claim.thread,
        claim.bot,
        claim.run,
        first,
        last,
    )


class _Model:
    """Stands in for the model that writes the summary, and keeps what it was asked."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def __call__(self, pending: object, prompt: str, user: UUID) -> SummaryAnswer:
        self.prompts.append(prompt)
        return SummaryAnswer(f"summary {len(self.prompts)}", 100, 10, 0)


def _summarizer(
    pool: DatabasePool, model: _Model, *, days: int = 30, policy: Policy = DEFAULT
) -> ConversationSummarizer:
    return ConversationSummarizer(
        pool,
        Vault([b"x" * 32]),
        policy,
        options=RunOptions(summary_wanted_for_days=days),
        ask=model,
    )


def _reader(pool: DatabasePool, user: UUID) -> AsyncClient:
    app = FastAPI()

    async def problem(_: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, Problem)
        return JSONResponse({"title": error.title}, status_code=error.status)

    app.add_exception_handler(Problem, problem)
    app.include_router(
        activity_routes(FixedAuthentication(Identity(user, uuid4(), "stamp"), pool), pool, DEFAULT)
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="https://test")


async def _open(pool: DatabasePool, claim: Claim) -> dict[str, Any]:
    async with _reader(pool, claim.user) as client:
        response = await client.get(f"/api/spaces/{claim.space}/threads/{claim.thread}/summary")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _next_run_reads(pool: DatabasePool, claim: Claim) -> list[CanonicalMessage]:
    key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
    return list(await PostgresCanonicalHistory(pool, key, str(claim.run)).load())


async def _wanted(database: asyncpg.Connection, claim: Claim) -> object:
    return await database.fetchval(
        "SELECT summary_wanted_at FROM threads WHERE id=$1", claim.thread
    )


@pytest.mark.parametrize("compaction", NOT_SUMMARIZING)
async def test_a_conversation_nobody_reads_the_summary_of_gets_none_and_costs_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool, compaction: str
) -> None:
    claim = await _conversation(database, spoken=400, compaction=compaction)
    model = _Model()
    await _summarizer(app_pool, model).summarize(claim)
    assert not model.prompts
    assert not await database.fetchval("SELECT count(*) FROM usage_records")
    assert await database.fetchval("SELECT summary FROM threads WHERE id=$1", claim.thread) is None


async def test_opening_the_summary_makes_the_next_completed_run_write_one(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    model = _Model()
    before = await _open(app_pool, claim)
    assert before["text"] is None and before["serverWrites"] is True
    await _summarizer(app_pool, model).summarize(claim)
    after = await _open(app_pool, claim)
    assert after["text"] == "summary 1" and after["messagesCovered"] == 34
    assert await database.fetchval("SELECT count(*) FROM usage_records") == 1
    # The bot shortens another way, so its next run still reads the conversation itself.
    assert len(await _next_run_reads(app_pool, claim)) == 40


@pytest.mark.parametrize(("opened", "written"), [(29, True), (31, False)])
async def test_a_summary_nobody_opened_for_thirty_days_is_no_longer_rewritten(
    database: asyncpg.Connection, app_pool: DatabasePool, opened: int, written: bool
) -> None:
    claim = await _conversation(database)
    await _opened_days_ago(database, claim, opened)
    model = _Model()
    await _summarizer(app_pool, model).summarize(claim)
    assert bool(model.prompts) is written
    assert (await _open(app_pool, claim))["text"] == ("summary 1" if written else "an old summary")


async def test_with_the_wanted_days_set_to_zero_an_opened_summary_is_always_kept_up(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    model = _Model()
    await _summarizer(app_pool, model, days=0).summarize(claim)
    assert not model.prompts
    await _opened_days_ago(database, claim, 4_000)
    await _summarizer(app_pool, model, days=0).summarize(claim)
    assert len(model.prompts) == 1


async def _opened_days_ago(database: asyncpg.Connection, claim: Claim, days: int) -> None:
    await database.execute(
        """UPDATE threads SET summary='an old summary',summary_through_position=1,
             summary_updated_at=now(),summary_wanted_at=now()-make_interval(days=>$2) WHERE id=$1""",
        claim.thread,
        days,
    )


async def test_a_bot_that_compacts_by_summarization_is_summarized_without_being_asked(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, compaction="summarization")
    model = _Model()
    await _summarizer(app_pool, model).summarize(claim)
    assert await _wanted(database, claim) is None
    history = await _next_run_reads(app_pool, claim)
    first = history[0].parts[0]
    assert isinstance(first, TextPart) and "summary 1" in first.text
    assert len(history) == 7


async def test_reading_the_summary_marks_the_conversation_so_the_server_keeps_it_up(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    await _open(app_pool, claim)
    marked = await _wanted(database, claim)
    assert marked is not None
    await _open(app_pool, claim)
    assert await _wanted(database, claim) == marked, "marked again within a day"
    await database.execute(
        "UPDATE threads SET summary_wanted_at=now()-interval '25 hours' WHERE id=$1", claim.thread
    )
    old = await _wanted(database, claim)
    await _open(app_pool, claim)
    assert await _wanted(database, claim) != old


async def test_a_mark_that_cannot_be_written_does_not_fail_the_read(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    await database.execute(
        """UPDATE threads SET summary='kept',summary_through_position=3,
             summary_updated_at=now() WHERE id=$1""",
        claim.thread,
    )
    await database.execute("REVOKE UPDATE (summary_wanted_at) ON threads FROM drover_app")
    assert (await _open(app_pool, claim))["text"] == "kept"
    assert await _wanted(database, claim) is None


async def test_another_member_reading_a_private_conversations_summary_gets_not_found_and_marks_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    member = uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'other','OTHER','other@test','OTHER@TEST',true,$2,$3,false,false,false,0)""",
        member,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        claim.space,
        member,
    )
    async with _reader(app_pool, member) as client:
        path = f"/api/spaces/{claim.space}/threads/{claim.thread}/summary"
        assert (await client.get(path)).status_code == 404
    assert await _wanted(database, claim) is None


async def test_a_side_chat_is_never_marked_and_never_summarized(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, compaction="summarization")
    await database.execute("UPDATE threads SET is_main=false WHERE id=$1", claim.thread)
    model = _Model()
    assert (await _open(app_pool, claim))["text"] is None
    assert await _wanted(database, claim) is None
    await database.execute("UPDATE threads SET summary_wanted_at=now() WHERE id=$1", claim.thread)
    await _summarizer(app_pool, model, days=0).summarize(claim)
    assert not model.prompts


async def test_nothing_is_written_when_the_server_writes_no_summaries(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    await _open(app_pool, claim)
    model = _Model()
    off = Policy.resolve("self_hosted", {"AllowConversationSummaries": "false"})
    await _summarizer(app_pool, model, policy=off).summarize(claim)
    assert not model.prompts


async def test_a_long_backlog_is_read_in_slices_and_caught_up_two_hundred_at_a_time(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = await _conversation(database, spoken=5_000, compaction="summarization")
    read: list[int] = []
    original = summaries._message

    def message(row: asyncpg.Record) -> summaries.SummaryMessage:
        read.append(row["position"])
        return original(row)

    monkeypatch.setattr(summaries, "_message", message)
    model = _Model()
    for covered in (200, 400, 600):
        read.clear()
        await _summarizer(app_pool, model).summarize(claim)
        assert len(read) == summaries.MESSAGES_READ
        assert (
            await database.fetchval(
                "SELECT summary_through_position FROM threads WHERE id=$1", claim.thread
            )
            == covered
        )
    assert [prompt.count("Person: said") for prompt in model.prompts] == [200, 200, 200]


async def test_a_later_runs_messages_wait_for_that_run(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=30, compaction="summarization")
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_user_id,parts)
           SELECT gen_random_uuid(),$1,$2,$3,i,'user',$2,
                  jsonb_build_array(jsonb_build_object('type','text','text','later '||i))
             FROM generate_series(31,60) i""",
        claim.space,
        claim.user,
        claim.thread,
    )
    model = _Model()
    await _summarizer(app_pool, model).summarize(claim)
    assert len(model.prompts) == 1 and "later" not in model.prompts[0]


async def test_the_application_role_marks_a_summary_and_never_moves_a_conversation_to_another_owner(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database)
    async with claim.scope(app_pool).begin() as work:
        await work.connection.execute(
            "UPDATE threads SET summary_wanted_at=now() WHERE id=$1", claim.thread
        )
        await work.commit()
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with claim.scope(app_pool).begin() as work:
            await work.connection.execute(
                "UPDATE threads SET owner_user_id=owner_user_id WHERE id=$1", claim.thread
            )
