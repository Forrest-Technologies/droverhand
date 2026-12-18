from __future__ import annotations

import json
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_image_tool import _seed

from drover.agents.summary import SummaryAnswer
from drover.data import DatabasePool
from drover.vault import Vault
from drover.worker.summaries import ConversationSummarizer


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
