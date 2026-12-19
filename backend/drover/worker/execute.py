"""Execute one durable root run without holding a transaction across inference."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

import asyncpg
from fastapi.encoders import jsonable_encoder

from drover.agents.events import (
    AgentEvent,
    ApprovalRequested,
    ReasoningDelta,
    RunFinished,
    StepEstimated,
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
from drover.providers.failures import ProviderFailure
from drover.push.jobs import PushQueue
from drover.sandboxes import SandboxBroker
from drover.schedules.dispatch import push_outreach
from drover.threads.handoff import append_note
from drover.threads.service import message_view
from drover.worker import delegation
from drover.worker.cancellation import expire, finish_cancelled, place_trigger
from drover.worker.delivery import place, queue_next
from drover.worker.feed import MemoryFeed
from drover.worker.ledger import (
    Claim,
    LeaseLost,
    LeaseState,
    append,
    begin_step,
    carry,
    claim_next,
    notify,
    roll_up_usage,
)
from drover.worker.meter import (
    BOT_UNAVAILABLE,
    MODEL_UNAVAILABLE,
    THREAD_NOT_VISIBLE,
    MeteredUsage,
    Refused,
)
from drover.worker.options import LEASE_SECONDS, RunOptions
from drover.worker.replies import selected_quote
from drover.worker.routines import is_quiet, is_silent_reply, settle_end
from drover.worker.stream import RunStream, Sleep
from drover.worker.tools import (
    INTERRUPTED_END,
    RUNS_AGAIN,
    Governor,
    interrupt,
    keep_answer,
    preview,
)

type Execute = Callable[[Claim], AsyncIterator[AgentEvent]]
type AfterComplete = Callable[[Claim], Awaitable[None]]
type Clock = Callable[[], float]

_LOG = logging.getLogger(__name__)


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
    # Pieces are joined once, when the message is stored: appending to one growing string
    # copies it for every model piece.
    parts: list[tuple[str, list[str]]] = field(default_factory=list)
    length: int = 0
    # What the step's first model call was estimated to read, and whether it was shortened.
    estimated: int | None = None
    shortened: bool = False
    # A quiet routine or planning pass publishes complete replies only (RunSession.Delta).
    silent: bool = False
    # The calls this step asked for that wait for a person, as the reply keeps them.
    held: list[dict[str, object]] = field(default_factory=list)
    # Whether step.started is in the log: written at the step's first words, or with its first
    # held call when it said none.
    begun: bool = False
    # How much of ``parts`` was said by model calls that returned (parts, pieces of the last),
    # as anything but words follows a call's words only once the call is over.
    returned: tuple[int, int] = (0, 0)

    def message_parts(self) -> list[dict[str, str]]:
        return [{"type": kind, "text": "".join(pieces)} for kind, pieces in self.parts]

    def begin(self) -> dict[str, object] | None:
        """The step's step.started, the first time it is asked for."""
        if self.begun:
            return None
        self.begun = True
        return self.data

    def estimate(self, tokens: int, shortened: bool) -> None:
        """A model call's estimate, for the step.started not yet written."""
        if not self.begun:
            self.estimated, self.shortened = tokens, shortened

    def mark_returned(self) -> None:
        self.returned = (len(self.parts), len(self.parts[-1][1]) if self.parts else 0)

    def reply(self, *, returned_only: bool = False) -> list[dict[str, object]]:
        """The step's message as MessageParts.ToMessage stores a model's reply: its words, then
        its calls, in the order the model gave them. ``returned_only`` keeps the words of the
        model calls that returned, which the reference has stored by then
        (StoreChatHistoryAsync), and leaves the words of a call a stop cut off."""
        parts = self.parts
        if returned_only:
            count, pieces = self.returned
            parts = (
                [*parts[: count - 1], (parts[count - 1][0], parts[count - 1][1][:pieces])]
                if count
                else []
            )
        words: list[dict[str, object]] = [
            {"type": kind, "text": "".join(pieces)} for kind, pieces in parts
        ]
        return [*words, *self.held]

    @property
    def data(self) -> dict[str, object]:
        return {
            "step": self.number,
            "messageId": str(self.id),
            "estimatedInputTokens": self.estimated,
            "shortened": self.shortened,
        }


async def recover(work: TenantWork, claim: Claim, *, quiet: bool) -> int:
    """RunExecutor.RecoveryEvents: what an earlier execution left open is closed, after run.started.

    A step whose model call was cut off is completed when its message reached the thread, and
    discarded otherwise. A call the log saw requested and never saw finish is closed with what its
    row says, or as interrupted: its row then says so too, and the model is told the outcome is
    unknown (ToolCallLedger.SettledOutcome). A call still waiting for a person, a mention and a
    running delegation (resume_children asks it again) are left open, and so is a call this run
    started whose built-in tool may run again (RunTool.MayRunAgain): it is noted on the claim for
    the governor to run again before the model's turn (resume_reads), and closed as interrupted
    when the run ends without that.

    Every call the log holds tool.requested for is noted on the claim, so this execution does not
    request it again (RunExecutor.ExecuteSession: session.MarkRequested). Answers how many steps
    began. One statement reads the run's log once for all of it.
    """
    state = await work.connection.fetchrow(
        """WITH e AS MATERIALIZED (
             SELECT seq,type,data FROM run_events
             WHERE root_run_id=$2 AND run_id=$1 AND space_id=$3 AND type IN ('step.started',
               'step.discarded','message.completed','tool.requested','tool.completed')),
           tool AS (
             SELECT seq,type,data->>'toolCallId' AS call FROM e
             WHERE type IN ('tool.requested','tool.completed')),
           open AS (
             SELECT asked.seq,asked.call FROM tool asked WHERE asked.type='tool.requested'
             AND NOT EXISTS(SELECT 1 FROM tool done
               WHERE done.type='tool.completed' AND done.call=asked.call)),
           last AS (
             SELECT type,data FROM e
             WHERE type IN ('step.started','step.discarded','message.completed')
             ORDER BY seq DESC LIMIT 1)
           SELECT (SELECT type FROM last) AS last_type,(SELECT data::text FROM last) AS last_data,
             (SELECT count(*) FROM e WHERE type='step.started') AS steps,
             (SELECT array_agg(call) FROM tool WHERE type='tool.requested') AS requested,
             (SELECT json_agg(json_build_object('call',o.call,'status',tc.status,
                'tool_name',tc.tool_name,'result',tc.result,'is_error',tc.is_error,
                'ms',coalesce((extract(epoch FROM tc.finished_at-tc.started_at)*1000)::bigint,0),
                'model_call',tc.model_call_id,
                'again',tc.run_id=$1 AND tc.started_at IS NOT NULL AND t.source_kind='builtin'
                  AND tc.tool_name=ANY($4::text[]))
                ORDER BY o.seq)
              FROM open o LEFT JOIN tool_calls tc ON tc.id=o.call::uuid
              LEFT JOIN tools t ON t.id=tc.tool_id)::text AS open""",
        claim.run,
        claim.root or claim.run,
        claim.space,
        list(RUNS_AGAIN),
    )
    if state is None:
        raise LeaseLost()
    if state["last_type"] == "step.started":
        await _close_step(work, claim, json.loads(state["last_data"]), quiet=quiet)
    claim.calls.before = frozenset(UUID(call) for call in state["requested"] or () if call)
    cut: list[tuple[UUID, str | None]] = []
    for row in json.loads(state["open"] or "[]"):
        status = row["status"]
        if (
            status in {"pending_approval", "claimed", "approved"}
            or row["tool_name"] == "bot_mention"
        ):
            continue
        if status == "running" and row["tool_name"] in delegation.NAMES:
            continue
        if status == "running" and row["again"]:
            claim.calls.rerun.append(UUID(row["call"]))
            continue
        if status == "running":
            cut.append((UUID(row["call"]), row["model_call"]))
        elif row["result"] is not None and row["model_call"]:
            claim.calls.settled[row["model_call"]] = UUID(row["call"])
        settled: dict[str, object] = (
            {
                "outcome": status,
                "isError": bool(row["is_error"]),
                "preview": preview(row["result"], (), str(row["tool_name"]).replace(".", "_")),
                "durationMs": row["ms"],
            }
            if row["result"] is not None and status != "running"
            else INTERRUPTED_END
        )
        await append(work, claim, "tool.completed", {"toolCallId": row["call"], **settled})
    await interrupt(work, claim, cut)
    return int(state["steps"])


async def _close_step(
    work: TenantWork, claim: Claim, started: dict[str, object], *, quiet: bool
) -> None:
    """RunExecutor.RecoveryEvents: a step an earlier execution left open is completed when its
    message reached the thread, and discarded otherwise. A quiet routine's silent reply is not
    announced (QuietRoutine.IsSilentReply)."""
    stored = await work.connection.fetchrow(
        "SELECT * FROM messages WHERE id=$1", UUID(str(started["messageId"]))
    )
    if stored is None or (quiet and is_silent_reply(json.loads(stored["parts"]))):
        await append(work, claim, "step.discarded", started)
        return
    message = message_view(stored)
    message["runPrincipalUserId"] = claim.user
    await append(work, claim, "message.completed", {"message": jsonable_encoder(message)})


async def _end_reruns(work: TenantWork, claim: Claim) -> None:
    """A cut-off call left to run again that this execution never ran is interrupted after all,
    so no client shows it running for good."""
    if not claim.calls.rerun:
        return
    rows = await work.connection.fetch(
        """SELECT id,model_call_id FROM tool_calls WHERE id=ANY($1::uuid[]) AND run_id=$2
           AND status='running' ORDER BY array_position($1::uuid[],id)""",
        claim.calls.rerun,
        claim.run,
    )
    claim.calls.rerun.clear()
    for row in rows:
        await append(work, claim, "tool.completed", {"toolCallId": row["id"], **INTERRUPTED_END})
    await interrupt(work, claim, [(row["id"], row["model_call_id"]) for row in rows])


async def close_open_calls(work: TenantWork, claim: Claim) -> None:
    """RunSession.CloseOpenWork: a call that started and never returned is reported as cancelled,
    unless it is a delegation whose child waits for a person."""
    rows = await work.connection.fetch(
        """WITH tool AS (
             SELECT seq,type,data->>'toolCallId' AS call FROM run_events
             WHERE root_run_id=$2 AND run_id=$1 AND space_id=$3
               AND type IN ('tool.started','tool.completed'))
           SELECT started.call FROM tool started
           WHERE started.type='tool.started' AND NOT EXISTS(
             SELECT 1 FROM tool done WHERE done.type='tool.completed' AND done.call=started.call)
           AND NOT EXISTS(SELECT 1 FROM tool_calls tc JOIN runs child ON child.id=tc.child_run_id
             WHERE tc.id=started.call::uuid AND child.status='waiting')
           ORDER BY started.seq""",
        claim.run,
        claim.root or claim.run,
        claim.space,
    )
    for row in rows:
        await append(
            work,
            claim,
            "tool.completed",
            {
                "toolCallId": row["call"],
                "outcome": "cancelled",
                "isError": True,
                "preview": "",
                "durationMs": 0,
            },
        )


async def _stop(task: asyncio.Task[None]) -> None:
    if not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class LeaseWatch:
    """Reads a run's lease every watch interval and renews it every renew interval."""

    def __init__(
        self, pool: DatabasePool, claim: Claim, options: RunOptions, clock: Clock = time.monotonic
    ) -> None:
        self._pool = pool
        self._claim = claim
        self._options = options
        self._clock = clock
        self._renewed = self._read = clock()

    async def read(self) -> LeaseState:
        renew = self._clock() - self._renewed >= self._options.lease_renew_interval
        try:
            lease = await self._claim.read_lease(self._pool, renew=renew)
        except Exception as error:  # noqa: BLE001 - any failed read is retried until the lease lapses.
            _LOG.warning(
                "Could not read the lease of run %s (%s); trying again",
                self._claim.run,
                type(error).__name__,
            )
            # A lease nobody could renew for this long has lapsed, and another claim may hold the run.
            return LeaseState(self._clock() - self._read < LEASE_SECONDS, False)
        if renew:
            self._renewed = self._clock()
        self._read = self._clock()
        return lease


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
        options: RunOptions | None = None,
        sleep: Sleep = asyncio.sleep,
        clock: Clock = time.monotonic,
    ) -> None:
        self.push = push
        self.memory = memory
        self.sandbox = sandbox
        self.policy = policy
        self.pool = pool
        self.execute = execute
        self.after_complete = after_complete
        self.options = options or RunOptions()
        self.sleep = sleep
        self.clock = clock

    async def run_one(self) -> bool:
        claim = await claim_next(self.pool)
        if claim is None:
            return False
        await self.run_claimed(claim)
        return True

    async def run_claimed(self, claim: Claim) -> None:
        """Execute a claimed root run, then the work that follows a run that was not taken over."""
        await self.run(claim)
        followups = [
            *(self.memory.remember(claim) for _ in [0] if self.memory is not None),
            *(self.after_complete(claim) for _ in [0] if self.after_complete is not None),
        ]
        if followups:
            await asyncio.gather(*followups)

    async def run(self, claim: Claim) -> None:
        """Execute the run while watching its row. A child writes through its root's stream.

        Cancelling this call is the worker stopping: the run is left as it is and a root's
        lease is released, so the next worker takes it over at once.
        """
        stream = None
        if claim.stream is None:
            stream = RunStream(self.pool, self.options, sleep=self.sleep)
            claim = replace(claim, stream=stream)
        watch = LeaseWatch(self.pool, claim, self.options, self.clock)
        # The run's step outlives a stop, so the end closes it as RunSession.CloseOpenWork does.
        step = Step()
        task = asyncio.create_task(self._execute(claim, step))
        try:
            while not task.done():
                tick = asyncio.ensure_future(self.sleep(self.options.watch_interval))
                try:
                    await asyncio.wait({task, tick}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    tick.cancel()
                if task.done():
                    break
                lease = await watch.read()
                if not lease.held:
                    raise LeaseLost()
                if lease.cancel_requested:
                    await _stop(task)
                    await self._finish(claim, step, "cancelled", "cancelled_by_user")
                    return
            await task
        except asyncio.CancelledError:
            await _stop(task)
            if not claim.root:
                await self._release(claim)
            raise
        finally:
            await _stop(task)
            if stream is not None:
                await stream.aclose()

    async def _release(self, claim: Claim) -> None:
        _LOG.info("The worker is stopping; run %s is released for another worker", claim.run)
        try:
            async with asyncio.timeout(5):
                await claim.release(self.pool)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as error:
            # The lease lapses on its own; a stop never waits on the database.
            _LOG.warning(
                "Run %s could not be released (%s); its lease will lapse",
                claim.run,
                type(error).__name__,
            )

    async def _execute(self, claim: Claim, step: Step) -> None:
        async with claim.begin(self.pool) as work:
            placed = await place(work, claim)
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
            quiet = is_quiet(
                row["trigger"],
                await work.connection.fetchval(
                    "SELECT origin FROM threads WHERE id=$1", claim.thread
                ),
            )
            step.silent = row["trigger"] == "initiative" or quiet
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
            # A root whose log holds nothing but its queueing and the messages just placed has
            # never run: there is nothing to close and no step begun, and nothing is read.
            fresh = not claim.root and row["last_event_seq"] - len(placed) <= 1
            step.number = 1 + (0 if fresh else await recover(work, claim, quiet=quiet))
            await work.commit()
        if step.number > 1:
            claim = replace(claim, placed=placed)
        if cancelled:
            await self._finish(claim, None, "cancelled", "cancelled_by_user")
            return
        if claim.attempt >= 3:
            await self._finish(claim, None, "failed", "lease_lost")
            return
        if not active:
            await self._refuse(claim, None, Refused(*BOT_UNAVAILABLE))
            return
        if not allowed:
            await self._refuse(claim, None, Refused(*THREAD_NOT_VISIBLE))
            return
        # RunSession.BeginStep: the step begins before its model call, so whatever the call
        # writes first (its words, a call it asks for, its usage) comes after step.started.
        claim.calls.begin_step, claim.calls.estimated = step.begin, step.estimate
        try:
            async for event in self.execute(claim):
                if not isinstance(event, (TextDelta, ReasoningDelta, UsageRecorded)):
                    step.mark_returned()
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
                        step.held.append(
                            await Governor(
                                self.pool, claim, self.policy, sandbox=self.sandbox
                            ).wait(event)
                        )
                    case StepEstimated(estimated_input_tokens=tokens, shortened=shortened):
                        # step.started is written once, before the first thing the step writes.
                        step.estimate(tokens, shortened)
                    case ToolCallFinished(call_id=call) if call in claim.calls.settled:
                        await keep_answer(self.pool, claim, claim.calls.settled.pop(call))
                    case ToolCallRequested() | ToolCallFinished():
                        # The governor commits these events in the transaction that handles the call.
                        continue
            raise RuntimeError("Runtime ended without a terminal event")
        except LeaseLost:
            raise
        except ChildWaiting:
            await self._finish(claim, step, "waiting", "awaiting_approval")
        except Refused as refused:
            await self._refuse(claim, step, refused)
        except RunLimit as error:
            await self._finish(claim, step, "failed", str(error))
        except (ValueError, RuntimeError, OSError) as error:
            # A refusal is the run's error alone: its status reason stays empty.
            await self._refuse(claim, step, _refusal(error))

    async def _delta(self, claim: Claim, step: Step, event: TextDelta | ReasoningDelta) -> None:
        kind = "text" if isinstance(event, TextDelta) else "reasoning"
        step.length += len(event.text)
        if step.length > 4_000_000:
            raise ValueError("Output limit exceeded")
        if claim.stream is None:
            raise RuntimeError("Model text is streamed by a runner")
        if not step.begun:
            async with claim.begin(self.pool) as work:
                # RunSession.BeginStep writes step.started before the model is called, so it
                # comes before the calls this step asks for: a call that arrived beside the
                # step's first words is requested after it.
                if claim.stream is not None:
                    await claim.stream.carry(work, claim)
                await begin_step(work, claim)
                await work.commit()
        if not step.parts or step.parts[-1][0] != kind:
            step.parts.append((kind, []))
        step.parts[-1][1].append(event.text)
        if not step.silent:
            await claim.stream.delta(claim, step.id, len(step.parts) - 1, kind, event.text)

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
            # The model call that used this began the step (RunSession.BeginStep).
            await begin_step(work, claim)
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

    async def _persist(
        self,
        work: TenantWork,
        claim: Claim,
        step: Step,
        *,
        quote: bool = True,
        reply: list[dict[str, object]] | None = None,
    ) -> None:
        """The step's reply at the end of the thread, and message.completed. The quote a
        reply_to call chose joins a finished run's reply only (RunExecutor.ApplyReplyQuote)."""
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
            json.dumps(
                [
                    *(await selected_quote(work, claim) if quote else []),
                    *(step.reply() if reply is None else reply),
                ]
            ),
        )
        if row is None:
            raise LeaseLost()
        message = message_view(row)
        message["runPrincipalUserId"] = claim.user
        await append(work, claim, "message.completed", {"message": jsonable_encoder(message)})

    async def _refuse(self, claim: Claim, step: Step | None, refused: Refused) -> None:
        await self._finish(claim, step, refused.status, refused.status_reason, error=refused.error)

    async def _finish(
        self,
        claim: Claim,
        step: Step | None,
        status: str,
        reason: str | None,
        checkpoint: StagedSession | None = None,
        *,
        error: dict[str, object] | None = None,
    ) -> None:
        """End or pause the run. ``error`` is what a failed run keeps; a limit's is also its reason."""
        async with claim.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", claim.thread
            )
            row = await claim.lock(work)
            # What the run said and has not logged is written first: a call the model asked
            # for begins its step. Nothing after this begins one.
            await carry(work, claim)
            claim.calls.begin_step = claim.calls.estimated = None
            if row["cancel_requested_at"]:
                status, reason = "cancelled", "cancelled_by_user"
            elif checkpoint and status in {"waiting", "completed"}:
                # The run.waiting written below, in this transaction, closes the answers the
                # next execution hands over (RunExecutor.ReadLastApprovalRequests).
                await checkpoint.publish(work)
            if status == "waiting" and await work.connection.fetchval(
                """SELECT true FROM tool_calls
                WHERE run_id=$1 AND status='pending_approval'
                AND tool_name IN ('computer.handover','computer.ask_secret')""",
                claim.run,
            ):
                reason = "awaiting_takeover"
            if status != "waiting":
                await _end_reruns(work, claim)
            ending = await settle_end(
                work,
                self.policy,
                row,
                claim.thread,
                status,
                step.reply() if step and (step.parts or step.held) else None,
            )
            swept: list[UUID] = []
            if status in {"failed", "cancelled"} and not claim.root:
                # RunExecutor.Finish: a running child runs inside its parent's delegation call,
                # so the stop reaches it first and its own Finish (deepest first) is written
                # before the root closes anything. The runs that were not running are swept
                # after the root's end (ThreadLine.EndOpenDescendants). Locked shallowest first,
                # as a cancel locks its branch, so the two never wait on each other in a circle.
                children = await work.connection.fetch(
                    """SELECT id,status FROM runs WHERE root_run_id=$1 AND id<>$1
                       AND status IN ('queued','running','waiting') ORDER BY depth,id FOR UPDATE""",
                    claim.run,
                )
                running = [child["id"] for child in children if child["status"] == "running"]
                swept = [child["id"] for child in children if child["status"] != "running"]
                if running:
                    await carry(work, claim)
                    await finish_cancelled(self.pool, work, row, running)
            if step and status == "waiting" and step.held:
                # PostgresChatHistoryProvider.StoreChatHistoryAsync stored the reply that asked
                # when its model call returned, and RunExecutor.Finish announces it before the
                # run waits: the run that resumes reads it from the thread, words and calls.
                await self._persist(work, claim, step, quote=False)
            elif step and step.begun:
                kept = step.reply(returned_only=True)
                if status == "completed" and step.parts and not ending.discard_reply:
                    await self._persist(work, claim, step)
                elif (
                    status in {"failed", "cancelled"}
                    and kept
                    and not step.silent
                    and not ending.discard_reply
                ):
                    # StoreChatHistoryAsync stored what the model calls that returned said
                    # before the run stopped: it stays, and is announced. Only words a stop cut
                    # off mid-call are lost (RunSession.CloseOpenWork).
                    await self._persist(work, claim, step, quote=False, reply=kept)
                else:
                    await append(work, claim, "step.discarded", step.data)
            if status in {"failed", "cancelled"}:
                # A completed run's calls have all returned, and a waiting one's open calls are
                # delegations waiting on a person: only an ending that cut work off has any.
                await close_open_calls(work, claim)
            usage = json.loads(row["usage"])
            if status != "failed":
                error = None
            elif error is None:
                error = {"code": reason, "message": "The run could not finish."}
            await append(
                work,
                claim,
                "run." + status,
                {
                    "status": status,
                    "reason": reason,
                    "error": {"kind": error["code"], "message": error["message"]}
                    if error
                    else None,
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
            if row["parent_run_id"] and status != "waiting":
                await append_note(work, claim.run)
            if status in {"failed", "cancelled"}:
                await expire(work, [claim.run])
                if not claim.root:
                    await place_trigger(work, row)
                    await finish_cancelled(self.pool, work, row, swept)
            await roll_up_usage(work, claim)
            if status != "waiting" and not claim.root:
                await queue_next(self.pool, work, claim)
            await notify(work, claim, "approval.waiting" if status == "waiting" else "run.finished")
            await work.commit()
        push_outreach(self.push, ending.delivery)
        if self.push and not row["parent_run_id"] and row["trigger"] != "initiative":
            # The queue outlives the run, so it gets the claim without the run's stream.
            self.push.submit(replace(claim, stream=None), status)


def _refusal(error: BaseException) -> Refused:
    """RunExecutor: a provider failure anywhere in the chain is the run's error, in the engine's codes."""
    seen: BaseException | None = error
    for _ in range(8):
        if seen is None:
            break
        if isinstance(seen, ProviderFailure):
            _LOG.warning(
                "Run failed at the model provider: %s (HTTP %s) %s",
                seen.kind,
                seen.status,
                seen.reason,
            )
            return Refused(seen.code, seen.message)
        seen = seen.__cause__ or seen.__context__
    return Refused(*MODEL_UNAVAILABLE)
