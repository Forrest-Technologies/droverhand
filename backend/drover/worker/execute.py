"""Execute one durable root run without holding a transaction across inference."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder

from drover.agents.events import (
    AgentEvent,
    ApprovalRequested,
    ReasoningDelta,
    RunFinished,
    TextDelta,
    ToolCallFinished,
    ToolCallRequested,
    UsageRecorded,
)
from drover.agents.governance import ChildWaiting
from drover.agents.sessions import PostgresSessionStore, SessionKey
from drover.data import DatabasePool, TenantWork
from drover.limits import RunLimit, Selection
from drover.policy import DEFAULT, Policy
from drover.push.jobs import PushQueue
from drover.sandboxes import SandboxBroker
from drover.threads.service import message_view
from drover.worker.cancellation import expire, finish_cancelled, place_trigger
from drover.worker.delivery import place, queue_next
from drover.worker.feed import MemoryFeed
from drover.worker.ledger import Claim, LeaseLost, append, claim_next, notify, roll_up_usage
from drover.worker.meter import MeteredUsage
from drover.worker.replies import selected_quote
from drover.worker.tools import Governor

type Execute = Callable[[Claim], AsyncIterator[AgentEvent]]
type AfterComplete = Callable[[Claim], Awaitable[None]]


class StagedSession(PostgresSessionStore):
    """Hold this turn's checkpoint until the worker owns the commit decision."""

    pending: tuple[SessionKey, dict[str, object]] | None = None

    async def save(self, key: SessionKey, value: dict[str, object]) -> None:
        self.pending = (key, value)

    async def publish(self, work: TenantWork) -> None:
        if self.pending is None:
            raise RuntimeError("Missing framework checkpoint")
        await self.save_in(work, *self.pending)


@dataclass(frozen=True, slots=True)
class Terminal(RunFinished):
    checkpoint: StagedSession


@dataclass(slots=True)
class Step:
    id: UUID = field(default_factory=uuid4)
    number: int = 1
    parts: list[dict[str, str]] = field(default_factory=list)
    length: int = 0

    @property
    def data(self) -> dict[str, object]:
        return {
            "step": self.number,
            "messageId": str(self.id),
            "estimatedInputTokens": None,
            "shortened": False,
        }


class Runner:
    def __init__(
        self,
        pool: DatabasePool,
        execute: Execute,
        policy: Policy = DEFAULT,
        push: PushQueue | None = None,
        *,
        memory: MemoryFeed | None = None,
        sandbox: SandboxBroker | None = None,
        after_complete: AfterComplete | None = None,
    ) -> None:
        self.push = push
        self.memory = memory
        self.sandbox = sandbox
        self.policy = policy
        self.pool = pool
        self.execute = execute
        self.after_complete = after_complete

    async def run_one(self) -> bool:
        claim = await claim_next(self.pool)
        if claim is None:
            return False
        await self.run(claim)
        followups = [
            *(self.memory.remember(claim) for _ in [0] if self.memory is not None),
            *(self.after_complete(claim) for _ in [0] if self.after_complete is not None),
        ]
        if followups:
            await asyncio.gather(*followups)
        return True

    async def run(self, claim: Claim) -> None:
        task = asyncio.create_task(self._execute(claim))
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=1)
                if done:
                    await task
                    return
                if not await claim.renew(self.pool):
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    await self._finish(claim, None, "cancelled", "cancelled_by_user")
                    return
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def _execute(self, claim: Claim) -> None:
        step = Step()
        async with claim.begin(self.pool) as work:
            await place(work, claim)
            row = await claim.lock(work)
            allowed = await work.connection.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2",
                claim.space,
                claim.user,
            )
            # A live private input holds the advisory lock checked by sys.claim_runs.
            # Recover a crashed input as indeterminate without retyping the value.
            await work.connection.execute(
                """UPDATE tool_calls SET status='completed',finished_at=now(),
                result='{"typed":false,"note":"The value was not confirmed typed."}'::jsonb
                WHERE run_id=$1 AND status='claimed' AND tool_name='computer.ask_secret'""",
                claim.run,
            )
            cancelled = row["cancel_requested_at"] is not None
            active = await work.connection.fetchval(
                "SELECT status='active' FROM bots WHERE id=$1", claim.bot
            )
            await append(
                work,
                claim,
                "run.started",
                {
                    "status": "running",
                    "reason": None,
                    "error": None,
                    "attempt": claim.attempt,
                    "usage": None,
                },
            )
            previous = await work.connection.fetchrow(
                """SELECT type,data FROM run_events WHERE root_run_id=$2 AND run_id=$1
                   AND type IN ('step.started','step.discarded','message.completed')
                   ORDER BY seq DESC LIMIT 1""",
                claim.run,
                claim.root or claim.run,
            )
            if previous and previous["type"] == "step.started":
                await append(work, claim, "step.discarded", json.loads(previous["data"]))
            step.number = 1 + await work.connection.fetchval(
                "SELECT count(*) FROM run_events WHERE run_id=$1 AND type='step.started'", claim.run
            )
            await work.commit()
        if cancelled:
            await self._finish(claim, None, "cancelled", "cancelled_by_user")
            return
        if not allowed or not active or claim.attempt >= 3:
            await self._finish(
                claim, None, "failed", "lease_lost" if claim.attempt >= 3 else "unavailable"
            )
            return
        try:
            async for event in self.execute(claim):
                match event:
                    case TextDelta() | ReasoningDelta():
                        await self._delta(claim, step, event)
                    case UsageRecorded():
                        await self._usage(claim, step, event)
                    case RunFinished(outcome=outcome):
                        await self._finish(
                            claim,
                            step,
                            outcome,
                            "awaiting_approval" if outcome == "waiting" else None,
                            event.checkpoint if isinstance(event, Terminal) else None,
                        )
                        return
                    case ApprovalRequested():
                        await Governor(self.pool, claim, self.policy, sandbox=self.sandbox).wait(
                            event
                        )
                    case ToolCallRequested() | ToolCallFinished():
                        # The governor commits these events in the transaction that handles the call.
                        continue
            raise RuntimeError("Runtime ended without a terminal event")
        except LeaseLost:
            raise
        except ChildWaiting:
            await self._finish(claim, step, "waiting", "awaiting_approval")
        except RunLimit as error:
            await self._finish(claim, step, "failed", str(error))
        except (ValueError, RuntimeError, OSError):
            await self._finish(claim, step, "failed", "model_unavailable")

    async def _delta(self, claim: Claim, step: Step, event: TextDelta | ReasoningDelta) -> None:
        kind = "text" if isinstance(event, TextDelta) else "reasoning"
        step.length += len(event.text)
        if step.length > 4_000_000:
            raise ValueError("Output limit exceeded")
        async with claim.begin(self.pool) as work:
            if not step.parts:
                await append(work, claim, "step.started", step.data)
            if not step.parts or step.parts[-1]["type"] != kind:
                step.parts.append({"type": kind, "text": ""})
            step.parts[-1]["text"] += event.text
            await append(
                work,
                claim,
                "message.delta",
                {
                    "messageId": str(step.id),
                    "partIndex": len(step.parts) - 1,
                    "kind": kind,
                    "text": event.text,
                },
            )
            await work.commit()

    async def _usage(self, claim: Claim, step: Step, event: UsageRecorded) -> None:
        async with claim.begin(self.pool) as work:
            run = await claim.lock(work)
            db = work.connection
            if isinstance(event, MeteredUsage):
                selected = event.selected
            else:
                row = await db.fetchrow(
                    "SELECT model_connection_id,model FROM bots WHERE id=$1", claim.bot
                )
                if row is None:
                    raise LeaseLost()
                selected = Selection.create(row["model_connection_id"], row["model"], {})
            cost = selected.cost(event)
            await db.execute(
                """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,
                      model,input_tokens,output_tokens,cached_tokens,cost,currency,principal_user_id)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)""",
                uuid4(),
                claim.space,
                claim.run,
                run["root_run_id"],
                claim.bot,
                selected.connection,
                selected.model,
                event.input_tokens,
                event.output_tokens,
                event.cached_input_tokens,
                cost,
                selected.currency,
                claim.user,
            )
            await db.execute(
                """UPDATE runs SET usage=usage||jsonb_build_object(
                'input_tokens',coalesce((usage->>'input_tokens')::bigint,0)+$2::bigint,
                'output_tokens',coalesce((usage->>'output_tokens')::bigint,0)+$3::bigint,
                'cached_tokens',coalesce((usage->>'cached_tokens')::bigint,0)+$4::bigint,
                'cost',coalesce((usage->>'cost')::numeric,0)+coalesce($5::numeric,0),
                'metered_calls',coalesce((usage->>'metered_calls')::int,0)+CASE WHEN $2>0 OR $3>0 THEN 1 ELSE 0 END)
                WHERE id=$1""",
                claim.run,
                event.input_tokens,
                event.output_tokens,
                event.cached_input_tokens,
                cost,
            )
            await append(
                work,
                claim,
                "usage.recorded",
                {
                    "step": step.number,
                    "input": event.input_tokens,
                    "output": event.output_tokens,
                    "cached": event.cached_input_tokens,
                    "cost": float(cost) if cost is not None else None,
                    "currency": selected.currency,
                },
            )
            await work.commit()

    async def _persist(self, work: TenantWork, claim: Claim, step: Step) -> None:
        row = await work.connection.fetchrow(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                     author_bot_id,run_id,parts,parent_id,model)
               SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,'assistant',$5,$6,$7,last.id,coalesce(t.model,b.model)
               FROM bots b JOIN threads t ON t.id=$4 AND t.bot_id=b.id LEFT JOIN LATERAL (SELECT position,id FROM messages
                 WHERE thread_id=$4 AND position IS NOT NULL AND shelved_at IS NULL
                 ORDER BY position DESC LIMIT 1) last ON true WHERE b.id=$5 RETURNING *""",
            step.id,
            claim.space,
            claim.audience,
            claim.thread,
            claim.bot,
            claim.run,
            json.dumps([*await selected_quote(work, claim), *step.parts]),
        )
        if row is None:
            raise LeaseLost()
        message = message_view(row)
        message["runPrincipalUserId"] = claim.user
        await append(work, claim, "message.completed", {"message": jsonable_encoder(message)})

    async def _finish(
        self,
        claim: Claim,
        step: Step | None,
        status: str,
        reason: str | None,
        checkpoint: StagedSession | None = None,
    ) -> None:
        async with claim.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR UPDATE", claim.thread
            )
            row = await claim.lock(work)
            if row["cancel_requested_at"]:
                status, reason = "cancelled", "cancelled_by_user"
            elif checkpoint and status in {"waiting", "completed"}:
                await checkpoint.publish(work)
                await work.connection.execute(
                    """UPDATE tool_calls SET cleared_at=now()
                    WHERE run_id=$1 AND approval_request_id IS NOT NULL AND cleared_at IS NULL
                    AND status IN ('denied','completed','failed')""",
                    claim.run,
                )
            if status == "waiting" and await work.connection.fetchval(
                """SELECT true FROM tool_calls
                WHERE run_id=$1 AND status='pending_approval'
                AND tool_name IN ('computer.handover','computer.ask_secret')""",
                claim.run,
            ):
                reason = "awaiting_takeover"
            if step and step.parts:
                if status == "completed":
                    await self._persist(work, claim, step)
                else:
                    await append(work, claim, "step.discarded", step.data)
            usage = json.loads(row["usage"])
            error = (
                {"code": reason, "message": "The run could not finish."}
                if status == "failed"
                else None
            )
            await append(
                work,
                claim,
                "run." + status,
                {
                    "status": status,
                    "reason": reason,
                    "error": {"kind": reason, "message": error["message"]} if error else None,
                    "attempt": claim.attempt,
                    "usage": {
                        "input": usage.get("input_tokens", 0),
                        "output": usage.get("output_tokens", 0),
                        "cached": usage.get("cached_tokens", 0),
                        "cost": usage.get("cost", 0),
                    },
                },
            )
            await work.connection.execute(
                """UPDATE runs SET status=$2::text,status_reason=$3,error=$4,lease_owner=NULL,
                   lease_expires_at=NULL,finished_at=CASE WHEN $2='waiting' THEN NULL ELSE now() END,
                   waiting_since=CASE WHEN $2='waiting' THEN now() END WHERE id=$1""",
                claim.run,
                status,
                reason,
                json.dumps(error) if error else None,
            )
            await work.connection.execute(
                "UPDATE threads SET last_activity_at=now() WHERE id=$1", claim.thread
            )
            if status in {"failed", "cancelled"}:
                await expire(work, [claim.run])
                if not claim.root:
                    await place_trigger(work, row)
                    children = await work.connection.fetch(
                        """SELECT id FROM runs WHERE root_run_id=$1 AND id<>$1
                           AND status IN ('queued','running','waiting') ORDER BY id FOR UPDATE""",
                        claim.run,
                    )
                    await finish_cancelled(
                        self.pool, work, row, [child["id"] for child in children]
                    )
            await roll_up_usage(work, claim)
            if status != "waiting" and not claim.root:
                await queue_next(self.pool, work, claim)
            await notify(work, claim, "approval.waiting" if status == "waiting" else "run.finished")
            await work.commit()
        if self.push and not row["parent_run_id"] and row["trigger"] != "initiative":
            self.push.submit(claim, status)
