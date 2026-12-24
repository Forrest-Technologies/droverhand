"""How full the bot's context was on the last run, what filled it, and Shorten now (#1312)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from httpx import ASGITransport, AsyncClient
from test_run_shaping_postgres import Reply, _world
from test_summary_readers_postgres import (
    NOT_SUMMARIZING,
    _conversation,
    _Model,
    _next_run_reads,
    _reader,
    _summarizer,
)

from drover.accounts.credentials import Identity
from drover.agents.context import PARTS, ContextPart, shared_out
from drover.agents.history import TextPart
from drover.agents.summary import SummaryAnswer
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.threads.context_meter import (
    BUSY,
    NOT_OFFERED,
    NOT_WRITTEN,
    NOTHING,
    SIDE_CHAT,
    read_context,
    shorten,
)
from drover.threads.service import HANDOFF_READ_ONLY
from drover.threads.versions import version_routes
from drover.worker import summaries
from drover.worker.ledger import Claim


def _measured(answer: str) -> Reply:
    """A model that reports a token for every four characters it was sent."""

    def reply(body: dict[str, Any]) -> web.Response:
        read = len(json.dumps(body)) // 4
        usage = {"prompt_tokens": read, "completion_tokens": 2, "total_tokens": read + 2}
        if not body.get("stream"):
            message = {"role": "assistant", "content": "They talked about a trip."}
            return web.json_response(
                {
                    "id": "summary",
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                    "usage": usage,
                }
            )
        delta = {"role": "assistant", "content": answer}
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": "stop"}]},
            {"choices": [], "usage": usage},
        ]
        text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return web.Response(text=text, content_type="text/event-stream")

    return reply


def test_the_reported_tokens_are_shared_out_in_proportion_and_add_up() -> None:
    estimates: dict[ContextPart, int] = {"instructions": 1, "tools": 1, "messages": 1}
    assert shared_out(estimates, 100) == {"instructions": 34, "tools": 33, "messages": 33}
    assert shared_out({"summary": 1, "messages": 3}, 8) == {"summary": 2, "messages": 6}
    assert shared_out({"tools": 0}, 7) == {"messages": 7}
    for total in (1, 2, 9, 1_000_003):
        assert sum(
            shared_out({"tools": 7, "notesAndSkills": 11, "summary": 13}, total).values()
        ) == (total)


async def test_parts_sum_to_the_reported_total(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool, context=64_000) as world:
        world.reply[0] = _measured("Done")
        client, prefix = world.client, world.prefix
        await database.execute("""UPDATE bots SET memory_settings='{"enabled":true}'::jsonb""")
        blocks = [{"name": "Tone", "text": "Be warm."}]
        assert (await client.put(prefix + "/instructions", json={"blocks": blocks})).is_success
        assert (await client.put("/api/account/style", json={"text": "Short."})).is_success
        note = {"text": "Lives in Lisbon."}
        assert (await client.post(prefix + "/me/memory/notes", json=note)).status_code == 201
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        path = f"{prefix}/threads/{thread}/context"
        assert (await client.get(path)).json() == {"tokens": 0, "parts": [], "ring": None}

        await world.run(thread, "Hello there")
        reported = len(json.dumps(world.called[-1])) // 4
        found = (await client.get(path)).json()
        assert found["tokens"] == reported == sum(part["tokens"] for part in found["parts"])
        assert found["ring"] == {"contextSize": 64_000, "percent": round(reported / 640)}
        named = [part["part"] for part in found["parts"]]
        assert named == [part for part in PARTS if part in named]
        assert {
            "spaceInstructions",
            "instructions",
            "outputStyle",
            "notesAndSkills",
            "messages",
        } <= set(named)


async def test_unknown_context_size_returns_no_ring(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool, context=None) as world:
        world.reply[0] = _measured("Done")
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        await world.run(thread, "Hello there")
        found = (await world.client.get(f"{world.prefix}/threads/{thread}/context")).json()
        assert found["ring"] is None
        assert found["tokens"] == sum(part["tokens"] for part in found["parts"]) > 0


@pytest.mark.parametrize("compaction", ["summarization", "none"])
async def test_shorten_now_shortens_the_conversation_and_the_ring_drops_on_the_next_run(
    database: asyncpg.Connection, app_pool: DatabasePool, compaction: str
) -> None:
    async with _world(database, app_pool, context=64_000) as world:
        world.reply[0] = _measured("An answer about the trip. " * 40)
        client, prefix = world.client, world.prefix
        await database.execute(
            "UPDATE bots SET memory_settings=$2::jsonb WHERE id=$1",
            UUID(world.bot),
            json.dumps({"compaction": compaction}),
        )
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        path = f"{prefix}/threads/{thread}/context"
        for _ in range(5):
            await world.run(thread, "Tell me about the trip. " * 40)
        full = (await client.get(path)).json()

        shortened = await client.post(path + "/shorten")
        assert shortened.status_code == 200, shortened.text
        assert shortened.json() == {"more": False}
        assert (await client.get(path)).json() == full

        await world.run(thread, "And then?")
        after = (await client.get(path)).json()
        assert after["ring"]["percent"] < full["ring"]["percent"]
        assert "summary" in {part["part"] for part in after["parts"]}
        sent = json.dumps(world.called[-1])
        assert "They talked about a trip." in sent
        again = await client.post(path + "/shorten")
        assert again.status_code == 200, "two more messages lie beyond the kept ones"
        nothing = await client.post(path + "/shorten")
        assert nothing.status_code == 409 and nothing.json()["title"] == NOTHING


def _scope(pool: DatabasePool, claim: Claim, user: UUID | None = None) -> TenantScope:
    return TenantScope(pool.raw_pool, TenantContext(claim.space, user or claim.user))


async def _shorten(
    pool: DatabasePool, claim: Claim, model: _Model | None = None, policy: Policy = DEFAULT
) -> bool:
    summarizer = _summarizer(pool, model or _Model(), policy=policy)
    result = await shorten(_scope(pool, claim), policy, summarizer, claim.user, claim.thread)
    return result.more


async def _refused(pool: DatabasePool, claim: Claim, policy: Policy = DEFAULT) -> tuple[int, str]:
    model = _Model()
    with pytest.raises(Problem) as refused:
        await _shorten(pool, claim, model, policy)
    assert not model.prompts
    return refused.value.status, refused.value.title


@pytest.mark.parametrize("compaction", NOT_SUMMARIZING)
async def test_a_bot_that_shortens_another_way_starts_from_the_summary_once_asked(
    database: asyncpg.Connection, app_pool: DatabasePool, compaction: str
) -> None:
    claim = await _conversation(database, spoken=12, compaction=compaction)
    assert len(await _next_run_reads(app_pool, claim)) == 12
    assert await _shorten(app_pool, claim) is False
    history = await _next_run_reads(app_pool, claim)
    assert len(history) == 7
    assert isinstance(first := history[0].parts[0], TextPart) and "summary 1" in first.text
    assert history[0].part == "summary"
    # Asking once is not opening the summary: later runs are not summarized for it.
    model = _Model()
    await _summarizer(app_pool, model).summarize(claim)
    assert not model.prompts
    assert (await _refused(app_pool, claim)) == (409, NOTHING)


async def test_a_summary_kept_for_the_person_is_enough_to_shorten_with(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=10, compaction="none")
    await database.execute(
        """UPDATE threads SET summary='kept',summary_through_position=4,summary_updated_at=now()
           WHERE id=$1""",
        claim.thread,
    )
    model = _Model()
    assert await _shorten(app_pool, claim, model) is False
    assert not model.prompts and len(await _next_run_reads(app_pool, claim)) == 7


async def test_a_long_conversation_is_shortened_as_far_as_one_request_has_time_for(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = await _conversation(database, spoken=700, compaction="none")
    limit = DEFAULT.limit("MaxConversationSummarySeconds")
    clock = iter([0.0, 1.0, limit + 1.0])
    monkeypatch.setattr(summaries, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    model = _Model()
    assert await _shorten(app_pool, claim, model) is True
    assert len(model.prompts) == 2
    monkeypatch.setattr(summaries, "time", SimpleNamespace(monotonic=lambda: 0.0))
    assert await _shorten(app_pool, claim, model) is False
    assert len(model.prompts) == 4 and len(await _next_run_reads(app_pool, claim)) == 7
    assert await database.fetchval("SELECT count(*) FROM usage_records") == 4


async def test_shortening_is_refused_with_a_sentence_when_it_cannot_be_done(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=12)

    async def after(statement: str, back: str) -> tuple[int, str]:
        await database.execute(statement)
        refused = await _refused(app_pool, claim)
        await database.execute(back)
        return refused

    off = Policy.resolve(overrides={"AllowConversationSummaries": "false"})
    assert await _refused(app_pool, claim, off) == (409, NOT_OFFERED)
    assert await after("UPDATE threads SET is_main=false", "UPDATE threads SET is_main=true") == (
        409,
        SIDE_CHAT,
    )
    assert await after(
        "UPDATE threads SET origin='delegation'", "UPDATE threads SET origin='chat'"
    ) == (409, HANDOFF_READ_ONLY)
    assert await after(
        "UPDATE runs SET status='waiting'", "UPDATE runs SET status='completed'"
    ) == (409, BUSY)
    assert await after("UPDATE bots SET status='paused'", "UPDATE bots SET status='active'") == (
        409,
        "This bot is paused or removed, so it cannot answer.",
    )
    status, title = await after(
        "UPDATE model_connections SET status='disabled'",
        "UPDATE model_connections SET status='ready'",
    )
    assert status == 409 and title.startswith("The bot's model connection is missing")
    await database.execute("DELETE FROM messages WHERE position<=6")
    assert await _refused(app_pool, claim) == (409, NOTHING)


class _Failing(_Model):
    def __init__(self, failure: Exception | None) -> None:
        super().__init__()
        self.failure = failure

    async def __call__(self, pending: object, prompt: str, user: UUID) -> SummaryAnswer:
        if self.failure:
            raise self.failure
        return SummaryAnswer("  ", 100, 0, 0)


@pytest.mark.parametrize(
    ("failure", "status"), [(TimeoutError(), 502), (RuntimeError("private"), 502), (None, 409)]
)
async def test_a_summary_that_was_not_written_leaves_the_conversation_as_it_was(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    failure: Exception | None,
    status: int,
) -> None:
    claim = await _conversation(database, spoken=12, compaction="none")
    with pytest.raises(Problem) as refused:
        await _shorten(app_pool, claim, _Failing(failure))
    assert (refused.value.status, refused.value.title) == (status, NOT_WRITTEN)
    assert len(await _next_run_reads(app_pool, claim)) == 12


async def _another_member(database: asyncpg.Connection, claim: Claim) -> UUID:
    other = uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'other','OTHER','other@test','OTHER@TEST',true,'s','c',false,false,false,0)""",
        other,
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        claim.space,
        other,
    )
    return other


async def test_the_context_is_read_by_everyone_who_can_read_the_conversation_and_nobody_else(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=2)
    await database.execute(
        """UPDATE runs SET context_use='{"tokens":50,"size":100,"parts":{"messages":50}}'"""
    )
    other = await _another_member(database, claim)
    summarizer = _summarizer(app_pool, _Model())
    theirs = _scope(app_pool, claim, other)
    with pytest.raises(Problem) as hidden:
        await read_context(theirs, claim.thread)
    assert hidden.value.status == 404
    with pytest.raises(Problem) as unwritten:
        await shorten(theirs, DEFAULT, summarizer, other, claim.thread)
    assert unwritten.value.status == 404

    # A conversation shared with the space is read by a member who did not start it.
    everyone = UUID(int=0)
    await database.execute("DELETE FROM messages")
    await database.execute("DELETE FROM tool_calls")
    await database.execute(
        "UPDATE threads SET audience_user_id=$2,is_main=false WHERE id=$1", claim.thread, everyone
    )
    found = await read_context(theirs, claim.thread)
    assert found.ring is not None and found.ring.percent == 50
    with pytest.raises(Problem) as unowned:
        await shorten(theirs, DEFAULT, summarizer, other, claim.thread)
    assert unowned.value.status == 403


async def test_clearing_the_context_ends_the_start_from_the_summary(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=12, compaction="none")
    assert await _shorten(app_pool, claim) is False
    async with _reader(app_pool, claim.user) as client:
        path = f"/api/spaces/{claim.space}/threads/{claim.thread}/context/clear"
        assert (await client.post(path)).status_code == 200
    row = await database.fetchrow(
        "SELECT summary,starts_from_summary FROM threads WHERE id=$1", claim.thread
    )
    assert row is not None and row["summary"] is None and row["starts_from_summary"] is False


async def test_removing_a_message_the_summary_covers_ends_the_start_from_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    claim = await _conversation(database, spoken=12, compaction="none")
    await database.execute(
        """UPDATE messages m SET parent_id=p.id FROM messages p
            WHERE p.thread_id=m.thread_id AND p.position=m.position-1"""
    )
    assert await _shorten(app_pool, claim) is False
    app = FastAPI()
    identity = Identity(claim.user, uuid4(), "stamp")
    app.include_router(version_routes(FixedAuthentication(identity, app_pool), app_pool))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        for position, kept in ((11, True), (3, False)):
            message = await database.fetchval("SELECT id FROM messages WHERE position=$1", position)
            path = f"/api/spaces/{claim.space}/threads/{claim.thread}/messages/{message}"
            assert (await client.delete(path)).status_code == 200
            starts = await database.fetchval(
                "SELECT starts_from_summary FROM threads WHERE id=$1", claim.thread
            )
            assert starts is kept
    assert len(await _next_run_reads(app_pool, claim)) == 10
