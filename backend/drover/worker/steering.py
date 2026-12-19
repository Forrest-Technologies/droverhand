"""Messages a person sends to steer a run, picked up at the run's next model call.

Port of the steering half of PostgresChatHistoryProvider (ListSteering, RuleOnArrivals, RunBotMentions,
AddMentionResults, OpenFiles and StoreChatHistoryAsync). The meter's read before each call says whether any
waits, so a call with none costs no read of its own. A waiting message passes the bot's arrival rules, runs its
bot mentions, has its files opened, and joins the model call with their quoted answers. It is given its place,
after the run's stored tool results, only once that call returns: a call that fails leaves it waiting, as .NET
does. The function loop keeps it for every later call of the run.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from uuid import UUID

from drover.agents.history import CanonicalMessage, TextPart, _parts, untrusted_parts
from drover.data import DatabasePool
from drover.decisions.service import Decisions
from drover.rules.runtime import RuleSet
from drover.worker.delivery import append_in_place
from drover.worker.guardrails import arrival_text, check_arrivals, counters, enabled
from drover.worker.ledger import Claim
from drover.worker.mentions import Mentions
from drover.worker.meter import Meter

type OpenFiles = Callable[[list[CanonicalMessage]], Awaitable[list[CanonicalMessage]]]


class Steering:
    """An inference check after the meter: hands the call the messages that steered the run since the last one."""

    def __init__(
        self,
        pool: DatabasePool,
        claim: Claim,
        meter: Meter,
        mentions: Mentions,
        rules: RuleSet,
        service: Decisions | None,
        open_files: OpenFiles | None = None,
    ) -> None:
        self.pool = pool
        self.claim = claim
        self.meter = meter
        self.mentions = mentions
        self.rules = rules
        self.service = service
        self.open_files = open_files
        # The messages handed to the call in flight, placed when it returns.
        self.taken: list[UUID] = []

    async def before_inference(self) -> Sequence[CanonicalMessage] | None:
        if not self.meter.steering:
            return None
        waiting, visible, counts = await self._waiting()
        if not waiting:
            return None
        # RuleOnArrivals: the messages pass the bot's arrival rules before the model reads them.
        await check_arrivals(
            self.pool,
            self.claim,
            self.rules,
            [(row["id"], arrival_text(parts)) for row, parts in waiting],
            counts,
            self.service,
        )
        mentioned = await self.mentions.run([row for row, _ in waiting])
        # A message whose mention found it changed waits, unplaced, for the next call or a run of its own.
        kept = [(row, parts) for row, parts in waiting if str(row["id"]) not in mentioned.deferred]
        if not kept:
            return None
        joined = [
            CanonicalMessage(
                "user",
                [
                    *_parts(parts, visible, include_images=True),
                    *(TextPart(text) for text in mentioned.references.get(str(row["id"]), [])),
                ],
                message_id=str(row["id"]),
                created_at=row["created_at"],
                run_id=str(self.claim.run),
                untrusted=untrusted_parts(parts),
            )
            for row, parts in kept
        ]
        if mentioned.references or any(m.untrusted for m in joined):
            # Text from outside the conversation joins: the run is tainted before the model reads it.
            async with self.claim.begin(self.pool) as work:
                await self.claim.lock(work)
                await work.connection.execute(
                    "UPDATE runs SET tainted=true WHERE id=$1", self.claim.run
                )
                await work.commit()
        if self.open_files is not None:
            # OpenFiles: with no transaction open; a message with no files costs no read.
            joined = await self.open_files(joined)
        self.taken = [row["id"] for row, _ in kept]
        return joined

    async def after_inference(self) -> None:
        """StoreChatHistoryAsync: the call returned, so the messages it read take their place."""
        taken, self.taken = self.taken, []
        if not taken:
            return
        c = self.claim
        async with c.begin(self.pool) as work:
            db = work.connection
            await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", c.thread)
            run = await c.lock(work)
            if run["cancel_requested_at"] is not None:
                return
            # A message placed meanwhile (by its mention) or changed into a non-steering one is left.
            still = await db.fetch(
                """SELECT id FROM messages WHERE id=ANY($1::uuid[]) AND thread_id=$2
                   AND position IS NULL AND shelved_at IS NULL AND steers AND NOT withheld
                   ORDER BY created_at,id FOR UPDATE""",
                taken,
                c.thread,
            )
            await append_in_place(work, c, [row["id"] for row in still])
            await work.commit()

    async def _waiting(
        self,
    ) -> tuple[list[tuple[Any, list[Any]]], set[str], dict[str, int]]:
        """ListSteering: the person's waiting steering messages, read without placing them."""
        c = self.claim
        async with c.begin(self.pool) as work:
            db = work.connection
            run = await c.lock(work)
            if run["cancel_requested_at"] is not None:
                return [], set(), {}
            pending = await db.fetch(
                """SELECT id,parts::text parts,created_at,edited_at FROM messages WHERE space_id=$1
                   AND thread_id=$2 AND position IS NULL AND shelved_at IS NULL AND steers
                   AND author_user_id=$3 AND NOT withheld ORDER BY created_at,id""",
                c.space,
                c.thread,
                c.user,
            )
            if not pending:
                return [], set(), {}
            decoded = [(row, json.loads(row["parts"])) for row in pending]
            referenced = [
                UUID(str(p["thread_id"]))
                for _, parts in decoded
                for p in parts
                if isinstance(p, dict) and p.get("type") == "thread_reference"
            ]
            visible = (
                {
                    str(r["id"])
                    for r in await db.fetch(
                        "SELECT id FROM threads WHERE id=ANY($1::uuid[])", referenced
                    )
                }
                if referenced
                else set()
            )
            counts = await counters(work, c) if enabled(self.rules, "message_arrives") else {}
            await work.commit()
        return decoded, visible, counts
