from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Self, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_image_tool import _seed

from drover.agents.summary import SummaryAnswer
from drover.data import DatabasePool
from drover.limits import Selection
from drover.providers import (
    ConversationConnections,
    OutboundConnections,
    ProviderClientFactory,
    ProviderConfig,
)
from drover.vault import Vault
from drover.worker import summaries
from drover.worker.summaries import ConversationSummarizer, SummaryPlan


@pytest.mark.parametrize("withdraw", [False, True])
async def test_summary_revalidates_messages_and_bills_even_discarded_answers(
    database: asyncpg.Connection, app_pool: DatabasePool, withdraw: bool
) -> None:
    claim, _, reply, _ = await _seed(database)
    await database.execute("UPDATE threads SET is_main=true WHERE id=$1", claim.thread)
    await database.execute(
        """UPDATE runs SET status='completed',status_reason=NULL,
        lease_owner=NULL,lease_expires_at=NULL,finished_at=now() WHERE id=$1""",
        claim.run,
    )
    await database.execute(
        """UPDATE messages SET parts='[{"type":"text","text":"early"}]' WHERE id=$1""", reply
    )
    await database.executemany(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_bot_id,run_id,parts)
           VALUES($1,$2,$3,$4,$5,'assistant',$6,$7,$8::jsonb)""",
        [
            (
                uuid4(),
                claim.space,
                claim.user,
                claim.thread,
                i,
                claim.bot,
                claim.run,
                json.dumps([{"type": "text", "text": str(i)}]),
            )
            for i in range(2, 21)
        ],
    )
    prompts = []

    async def ask(pending: object, prompt: str, user: UUID) -> SummaryAnswer:
        prompts.append(prompt)
        if withdraw:
            await database.execute("UPDATE messages SET withheld=true WHERE id=$1", reply)
        return SummaryAnswer("a summary", 120, 15, 3)

    await ConversationSummarizer(app_pool, Vault([b"x" * 32]), ask=ask).summarize(claim)
    assert len(prompts) == 1 and "early" in prompts[0]
    thread = await database.fetchrow(
        "SELECT summary,summary_through_position FROM threads WHERE id=$1", claim.thread
    )
    assert thread is not None
    assert tuple(thread) == ((None, None) if withdraw else ("a summary", 14))
    usage = json.loads(
        await database.fetchval("SELECT subtree_usage FROM runs WHERE id=$1", claim.run)
    )
    assert (
        usage["input_tokens"] == 120
        and usage["output_tokens"] == 15
        and usage["cached_tokens"] == 3
    )


async def test_a_conversation_that_is_not_due_is_counted_and_not_read(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim, _, reply, _ = await _seed(database)
    await database.execute("UPDATE threads SET is_main=true WHERE id=$1", claim.thread)
    await database.execute(
        """UPDATE runs SET status='completed',status_reason=NULL,
        lease_owner=NULL,lease_expires_at=NULL,finished_at=now() WHERE id=$1""",
        claim.run,
    )
    await database.execute("UPDATE messages SET position=100 WHERE id=$1", reply)
    read, asked = [], []
    original = summaries._message

    def message(row: asyncpg.Record) -> summaries.SummaryMessage:
        read.append(row["id"])
        return original(row)

    monkeypatch.setattr(summaries, "_message", message)

    async def ask(pending: object, prompt: str, user: UUID) -> SummaryAnswer:
        asked.append(prompt)
        return SummaryAnswer("a summary", 1, 1, 0)

    async def say(position: int, *parts: dict[str, str]) -> None:
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                   author_user_id,parts) VALUES($1,$2,$3,$4,$5,'user',$3,$6::jsonb)""",
            uuid4(),
            claim.space,
            claim.user,
            claim.thread,
            position,
            json.dumps(parts),
        )

    summarizer = ConversationSummarizer(app_pool, Vault([b"x" * 32]), ask=ask)

    async def compact(**settings: object) -> None:
        await database.execute(
            "UPDATE bots SET memory_settings=$2::jsonb WHERE id=$1", claim.bot, json.dumps(settings)
        )

    await compact(compact_at_tokens=1700)
    for position in range(1, 9):
        await say(position, {"type": "text", "text": 'é"\\\n' * 50})
    await summarizer.summarize(claim)
    assert not read and not asked
    # A picture makes the same few messages large enough.
    await say(9, {"type": "image", "file_id": str(uuid4()), "name": "pie.png"})
    # A bot that shortens its conversations another way never reads a summary, so none is paid for.
    await compact(compact_at_tokens=1700, compaction="sliding_window")
    await summarizer.summarize(claim)
    assert not read and not asked
    assert not await database.fetchval("SELECT count(*) FROM usage_records")
    await compact(compact_at_tokens=1700)
    await summarizer.summarize(claim)
    assert len(read) >= 10 and len(asked) == 1


def test_counting_never_overlooks_a_summary_that_is_due() -> None:
    assert not summaries._may_be_due(19, 10**9, None, None)
    assert summaries._may_be_due(20, 0, None, None)
    assert not summaries._may_be_due(20, 10**9, 1, 20)
    assert summaries._may_be_due(7, 500, 500, None)
    assert not summaries._may_be_due(7, 499, 500, None)
    assert not summaries._may_be_due(6, 10**9, 500, None)


@pytest.mark.parametrize("sign_in", [True, False])
async def test_a_summary_is_asked_and_kept_without_the_connections_key_or_tokens(
    monkeypatch: pytest.MonkeyPatch, sign_in: bool
) -> None:
    # ConversationSummarizer: Request(pass, new Redactor([pending.Key])) and Read redact with
    # the connection's key; for a sign-in that is its access token, and a renewal joins it.
    key, renewed = "conn-key-" + "c3" * 12, "renewed-" + "d4" * 12
    told: list[Callable[[str], None]] = []
    sent: list[str] = []

    class _Client:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

    borrowed: list[ConversationConnections | None] = []

    async def signed_in(
        *_: object,
        revealed: Callable[[str], None] | None = None,
        connections: ConversationConnections | None = None,
    ) -> _Client:
        borrowed.append(connections)
        if revealed is not None:
            revealed(key)
            told.append(revealed)
        return _Client()

    def create(_: ProviderConfig, connections: ConversationConnections | None) -> _Client:
        borrowed.append(connections)
        return _Client()

    async def asked(_: object, __: str, prompt: str, ___: int) -> SummaryAnswer:
        sent.append(prompt)
        for remember in told:
            remember(renewed)
        return SummaryAnswer(f"  It used {key} and {renewed}.  ", 1, 1, 0)

    monkeypatch.setattr(summaries, "load_signed_in_provider", signed_in)
    monkeypatch.setattr(summaries, "summarize", asked)
    monkeypatch.setattr(ProviderClientFactory, "create", create)
    pending = summaries._Pending(
        cast("SummaryPlan", None),
        None if sign_in else ProviderConfig("openai", "m", "https://example.invalid", key),
        sign_in,
        uuid4(),
        "m",
        cast("Selection", None),
        None,
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    connections = OutboundConnections()
    summarizer = ConversationSummarizer(
        cast("DatabasePool", None), Vault([b"x" * 32]), connections=connections
    )
    person = uuid4()
    answer = await summarizer._ask(pending, f"<conversation>\nPerson: my key {key}", person)
    assert sent == ["<conversation>\nPerson: my key [redacted]"]
    expected = "[redacted]" if sign_in else renewed
    assert answer.text == f"  It used [redacted] and {expected}.  "
    of = connections.of(
        pending.space,
        pending.thread,
        pending.connection,
        person=person,
        bot=pending.bot,
        use="summary",
    )
    assert borrowed == [of], "a summary uses its own connections, apart from the bot's replies"
    reply = replace(of, use="reply")
    assert of != reply, "a summary never borrows a connection a reply is using"
