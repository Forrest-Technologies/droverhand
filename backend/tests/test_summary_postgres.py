from __future__ import annotations

import json
from collections.abc import Callable
from typing import Self, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_image_tool import _seed

from drover.agents.summary import SummaryAnswer
from drover.data import DatabasePool
from drover.limits import Selection
from drover.providers import ProviderClientFactory, ProviderConfig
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

    async def signed_in(*_: object, revealed: Callable[[str], None] | None = None) -> _Client:
        if revealed is not None:
            revealed(key)
            told.append(revealed)
        return _Client()

    async def asked(_: object, __: str, prompt: str, ___: int) -> SummaryAnswer:
        sent.append(prompt)
        for remember in told:
            remember(renewed)
        return SummaryAnswer(f"  It used {key} and {renewed}.  ", 1, 1, 0)

    monkeypatch.setattr(summaries, "load_signed_in_provider", signed_in)
    monkeypatch.setattr(summaries, "summarize", asked)
    monkeypatch.setattr(ProviderClientFactory, "create", lambda _: _Client())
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
    )
    summarizer = ConversationSummarizer(cast("DatabasePool", None), Vault([b"x" * 32]))
    answer = await summarizer._ask(pending, f"<conversation>\nPerson: my key {key}", uuid4())
    assert sent == ["<conversation>\nPerson: my key [redacted]"]
    expected = "[redacted]" if sign_in else renewed
    assert answer.text == f"  It used [redacted] and {expected}.  "
