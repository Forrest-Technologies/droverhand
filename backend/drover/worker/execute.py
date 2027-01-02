"""Execute one durable root run without holding a transaction across inference."""

import asyncio
import json
import logging
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field, replace
from typing import cast
from uuid import UUID, uuid4

import asyncpg
from fastapi.encoders import jsonable_encoder

from drover import board_runs
from drover.agents.context import ContextUse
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
from drover.agents.governance import ChildWaiting, RunEnded
from drover.agents.history import _tool_call_id
from drover.agents.sessions import PostgresSessionStore, SessionKey
from drover.catalog import model_name, stored_names
from drover.data import DatabasePool, TenantWork, causes, database_was_away, storable
from drover.ids import uuid7
from drover.limits import RunLimit, Selection
from drover.policy import DEFAULT, Policy
from drover.providers.failures import ProviderError, ProviderFailure
from drover.push.jobs import PushQueue
from drover.sandboxes import SandboxBroker
from drover.schedules.dispatch import push_outreach
from drover.threads.handoff import append_note
from drover.threads.service import message_view
from drover.work import touch_contended_project
from drover.worker import delegation
from drover.worker.cancellation import expire, finish_cancelled, place_trigger
from drover.worker.delivery import append_in_place, place, queue_next
from drover.worker.feed import MemoryFeed
from drover.worker.ledger import (
    Claim,
    LeaseLost,
    LeaseState,
    announce,
    append,
    begin_step,
    carry,
    claim_next,
    notify,
    on_rollback,
    roll_up_usage,
    write_event,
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
    preview,
)

type Execute = Callable[[Claim], AsyncIterator[AgentEvent]]
type AfterComplete = Callable[[Claim], Awaitable[None]]
type Clock = Callable[[], float]

_LOG = logging.getLogger(__name__)

_INTERNAL = ("internal", "The run failed unexpectedly. The server log has the details.")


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
    """The run's step: one model call (RunSession.BeginStep). Its reply is stored with this id
    when the call returns, and the next call is the next step."""

    id: UUID = field(default_factory=uuid7)
    number: int = 1
    # Pieces are joined once, when needed: appending to one growing string copies it for every
    # model piece.
    parts: list[tuple[str, list[str]]] = field(default_factory=list)
    length: int = 0
    # What the step's model call was estimated to read, and whether it was shortened.
    estimated: int | None = None
    shortened: bool = False
    # A quiet routine or planning pass publishes complete replies only (RunSession.Delta).
    silent: bool = False
    # A quiet routine: its silent reply is not announced (QuietRoutine.IsSilentReply).
    quiet: bool = False
    # Whether step.started is in the log: written at the step's first words, its usage, the
    # first call it asked for, or its stored reply.
    begun: bool = False
    # The run's last stored reply, and its parts, for the run's end.
    last: tuple[UUID, list[dict[str, object]]] | None = None
    # The model call's usage, recorded with its reply.
    usage: UsageRecorded | None = None
    # What filled the last model call's context, stored as the run ends.
    context: ContextUse | None = None

    def begin(self) -> dict[str, object] | None:
        """The step's step.started, the first time it is asked for."""
        if self.begun:
            return None
        self.begun = True
        return self.data

    def unbegin(self) -> None:
        """The step.started just asked for was not kept."""
        self.begun = False

    def estimate(self, tokens: int, shortened: bool) -> None:
        """A model call's estimate, for the step.started not yet written."""
        if not self.begun:
            self.estimated, self.shortened = tokens, shortened

    def next(self) -> None:
        """The next model call's step (RunSession.EndStep, then BeginStep)."""
        self.id, self.number = uuid7(), self.number + 1
        self.parts, self.estimated, self.shortened, self.begun = [], None, False, False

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
        stored_names(*RUNS_AGAIN),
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
        settled: dict[str, object] = (
            {
                "outcome": status,
                "isError": bool(row["is_error"]),
                "preview": preview(row["result"], (), model_name(str(row["tool_name"]))),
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
    rerun, claim.calls.rerun = claim.calls.rerun, []

    def owe() -> None:
        claim.calls.rerun = rerun

    on_rollback(claim, owe)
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
        await self.follow_up(claim)

    async def follow_up(self, claim: Claim) -> None:
        """The memory write and the summary after a run. The run has ended and holds no lease, so
        what fails here is logged and changes nothing about it, and neither waits for the other."""
        followups = [
            *(self.memory.remember(claim) for _ in [0] if self.memory is not None),
            *(self.after_complete(claim) for _ in [0] if self.after_complete is not None),
        ]
        for failed in await asyncio.gather(*followups, return_exceptions=True):
            if isinstance(failed, Exception):
                _LOG.warning("The work after run %s failed (%s)", claim.run, type(failed).__name__)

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
        task = asyncio.create_task(self._execute_or_fail(claim, step))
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
                if task.done():
                    # The run ended while this waited for its turn to read, and an ended run
                    # is held by nobody.
                    break
                if not lease.held:
                    # The run's own last commit gives the lease up too. A run that ended while its
                    # row was read is done in a moment, and is still remembered and summarized.
                    await asyncio.wait({task}, timeout=self.options.watch_interval)
                    if task.done():
                        break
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

    async def _execute_or_fail(self, claim: Claim, step: Step) -> None:
        """Execute the run, and fail it at once on an error nothing in it expected.

        Left alone, such a run would be claimed again when its lease lapses, pay for the model
        again and meet the same error. A lost lease leaves the run to its lease, and so does a
        database that was away or did not answer in time (``database_was_away``): the run's end
        could not be written either. A network error of anything else fails the run. A worker
        that is stopping writes nothing: ``run`` releases the lease.
        """
        try:
            await self._execute(claim, step)
        except LeaseLost:
            raise
        except Exception as error:
            if _stopping() or database_was_away(error):
                raise
            refused = _provider_refusal(error)
            if refused is None:
                _LOG.error("Run %s failed on an unexpected error\n%s", claim.run, _stack(error))
                refused = Refused(*_INTERNAL)
            if claim.stream is not None:
                claim.stream.forget(claim.run)
            try:
                await self._refuse(claim, step, refused)
            except LeaseLost:
                raise
            except Exception as again:
                if _stopping() or database_was_away(again):
                    raise
                # What was rolled back is owed again, and may be the very thing refused.
                _LOG.error(
                    "The failure of run %s could not be written with what it owed; "
                    "it is written without\n%s",
                    claim.run,
                    _stack(again),
                )
                _forgive(claim, step)
                await self._refuse(claim, step, refused)

    async def _execute(self, claim: Claim, step: Step) -> None:
        async with claim.begin(self.pool) as work:
            placed = await place(work, claim)
            row = await claim.lock(work)
            allowed = await work.connection.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2",
                claim.space,
                claim.user,
            )
            cancelled = row["cancel_requested_at"] is not None
            # A live input owner holds the session lock checked by sys.claim_runs.
            # Leave cancelled private requests claimed for _finish to deny with the run.
            # Resume an abandoned request once with a safe outcome. Never retry delivery.
            await work.connection.execute(
                """UPDATE tool_calls SET
                status=CASE WHEN tool_name='conversation_request_input' THEN 'approved' ELSE 'completed' END,
                finished_at=CASE WHEN tool_name<>'conversation_request_input' THEN now() END,
                result=CASE WHEN tool_name='conversation_request_input' THEN '{"status":"unavailable"}'::jsonb
                    ELSE '{"typed":false,"note":"The value was not confirmed typed."}'::jsonb END
                WHERE run_id=$1 AND status='claimed'
                AND (tool_name IN ('computer.ask_secret','computer_ask_secret')
                     OR (tool_name='conversation_request_input' AND NOT $2))""",
                claim.run,
                cancelled,
            )

            if row["board_number"] is not None and not await board_runs.current(
                work, row, self.policy
            ):
                cancelled = True
            active = await work.connection.fetchval(
                "SELECT status='active' FROM bots WHERE id=$1", claim.bot
            )
            # A deleting admin cannot see another member's private override. Resolve
            # it inside the member's audience before any run, including a regenerate.
            origin = await work.connection.fetchval(
                """WITH reset AS (
                     UPDATE threads SET model_connection_id=NULL,model=NULL,
                            reasoning_effort=NULL,web_search=NULL
                     WHERE id=$1 AND bot_id=space_id AND model_connection_id IS NOT NULL
                       AND NOT EXISTS(SELECT FROM model_connections c
                                      WHERE c.id=threads.model_connection_id))
                   SELECT origin FROM threads WHERE id=$1"""
                if claim.bot == claim.space
                else "SELECT origin FROM threads WHERE id=$1",
                claim.thread,
            )
            quiet = is_quiet(row["trigger"], origin)
            step.silent = row["trigger"] == "initiative" or quiet
            step.quiet = quiet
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
        claim.calls.estimated = step.estimate

        def begin() -> dict[str, object] | None:
            started = step.begin()
            if started is not None:
                on_rollback(claim, step.unbegin)
            return started

        claim.calls.step_number = lambda: step.number
        claim.calls.begin_step = begin

        async def store(reply: list[dict[str, object]]) -> None:
            await self._store(claim, step, reply)

        claim.calls.store = store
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
                    case StepEstimated(estimated_input_tokens=tokens, shortened=shortened):
                        # step.started is written once, before the first thing the step writes.
                        step.estimate(tokens, shortened)
                    case ToolCallFinished():
                        # The governor commits its events in the transaction that handles the
                        # call; the result the model is handed is stored with the next reply.
                        claim.calls.results.append(
                            {
                                "type": "tool_result",
                                "tool_call_id": str(_tool_call_id(claim.run, event.call_id)),
                                "call_id": event.call_id,
                                "is_error": event.is_error,
                                "result": json.loads(event.result),
                            }
                        )
                    case ToolCallRequested():
                        continue
            raise RuntimeError("Runtime ended without a terminal event")
        except LeaseLost:
            raise
        except ChildWaiting:
            await self._finish(claim, step, "waiting", "awaiting_approval")
        except RunEnded as ended:
            # RunSession.EndByRule at a tool call: the run ends as the rule says.
            if not isinstance(ended.ending, Refused):
                raise
            await self._refuse(claim, step, ended.ending)
        except Refused as refused:
            await self._refuse(claim, step, refused)
        except RunLimit as error:
            await self._finish(claim, step, "failed", str(error))
        except (ValueError, RuntimeError, OSError) as error:
            if _stopping() or database_was_away(error):
                raise
            # A refusal is the run's error alone: its status reason stays empty.
            await self._refuse(claim, step, _refusal(error))

    async def _delta(self, claim: Claim, step: Step, event: TextDelta | ReasoningDelta) -> None:
        kind = "text" if isinstance(event, TextDelta) else "reasoning"
        step.length += len(event.text)
        if step.length > 4_000_000:
            raise ValueError("Output limit exceeded")
        if claim.stream is None:
            raise RuntimeError("Model text is streamed by a runner")
        if not step.parts or step.parts[-1][0] != kind:
            step.parts.append((kind, []))
        part, said = len(step.parts) - 1, step.parts[-1][1]
        # A person waits for the first words of a part, so they are not batched.
        first = bool(event.text) and not any(said)
        said.append(event.text)
        shown = not step.silent
        if not step.begun:
            async with claim.begin(self.pool) as work:
                # RunSession.BeginStep writes step.started before the model is called, so it
                # comes before the calls this step asks for: a call that arrived beside the
                # step's first words is requested after it.
                await claim.stream.carry(work, claim)
                await begin_step(work, claim)
                if first and shown:
                    await claim.stream.first(work, claim, step.id, part, kind, event.text)
                    shown = False
                await work.commit()
        if shown:
            await claim.stream.delta(claim, step.id, part, kind, event.text, at_once=first)

    async def _usage(self, claim: Claim, step: Step, event: UsageRecorded) -> None:
        """A model call's usage is recorded with its reply, in the transaction that stores it
        (the call's usage comes as it ends). Usage no reply follows is recorded on its own."""
        if step.usage is not None:
            await self._flush_usage(claim, step)
        step.usage = event
        step.context = event.context or step.context

    async def _flush_usage(self, claim: Claim, step: Step) -> None:
        if step.usage is None:
            return
        async with claim.begin(self.pool) as work:
            await self._record_usage(work, claim, step, await claim.lock(work))
            await work.commit()

    @staticmethod
    async def _record_usage(
        work: TenantWork, claim: Claim, step: Step, run: asyncpg.Record
    ) -> None:
        event, step.usage = step.usage, None
        if event is None:
            return

        def owe() -> None:
            step.usage = step.usage or event

        on_rollback(claim, owe)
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
        await Runner.record_model_usage(work, claim, run, selected, event, step.number)

    @staticmethod
    async def record_model_usage(
        work: TenantWork,
        claim: Claim,
        run: asyncpg.Record,
        selected: Selection,
        event: UsageRecorded,
        number: int,
    ) -> None:
        db = work.connection
        cost = selected.cost(event)
        # A connection deleted while the model answered leaves its usage without one, as deleting
        # it does to the usage recorded before.
        await db.execute(
            """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,
                  model,input_tokens,output_tokens,cached_tokens,cost,currency,principal_user_id)
            VALUES($1,$2,$3,$4,$5,
              (SELECT id FROM model_connections WHERE id=$6 FOR KEY SHARE),
              $7,$8,$9,$10,$11,$12,$13)""",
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
                "step": number,
                "input": event.input_tokens,
                "output": event.output_tokens,
                "cached": event.cached_input_tokens,
                "cost": float(cost) if cost is not None else None,
                "currency": selected.currency,
            },
        )

    async def _store(self, claim: Claim, step: Step, reply: list[dict[str, object]]) -> None:
        """PostgresChatHistoryProvider.StoreChatHistoryAsync, when a model call returns: the
        round's tool results (the row's result preferred, ToolCallLedger.PreferRows; one the
        thread holds already is not stored again), the steering messages the call read, then
        the reply, with the step's id, in one transaction. A stop requested meanwhile stores
        nothing, and the step stays open (RunSession.EndStep). The reply is announced before
        the run's next act (RunSession.AnnounceStoredMessage), and the next call is the next step.
        """
        reply = _storable(_joined(reply))
        held = (
            not step.parts
            and not step.silent
            and claim.stream is not None
            and any(part["type"] in {"text", "reasoning"} for part in reply)
        )
        fired, ended = claim.calls.fired, claim.calls.ended
        claim.calls.fired, claim.calls.ended = [], None
        if (held and (fired or not step.begun)) or (fired and ended):
            # ReplyRules: the rules about replies are written when the call returns, then its
            # words are shown as they leave them, then the calls it asked for are requested
            # (in the store's transaction), all after step.started.
            async with claim.begin(self.pool) as work:
                await begin_step(work, claim)
                for data in fired:
                    await write_event(work, claim, "rule.fired", data)
                await work.commit()
            fired = []
        if held and claim.stream is not None:
            for index, part in enumerate(reply):
                if part["type"] in {"text", "reasoning"}:
                    await claim.stream.delta(
                        claim, step.id, index, str(part["type"]), str(part["text"])
                    )
        if ended is not None:
            # RunSession.EndByRule: the run ends; the reply is not stored, so the step is
            # discarded when the run finishes, and no call it asked for runs.
            raise ended
        results, steers = claim.calls.results, claim.calls.steers
        async with claim.begin(self.pool) as work:
            db = work.connection
            await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", claim.thread)
            run = await claim.lock(work)
            if run["cancel_requested_at"] is not None:
                # RunSession.EndStep: RequireNotStopping. No call it asked for runs.
                raise Refused(
                    "cancelled_by_user",
                    "The run was cancelled.",
                    is_reason=True,
                    status="cancelled",
                )
            await begin_step(work, claim)
            for data in fired:
                # A silent step's rules, with nothing shown before them.
                await write_event(work, claim, "rule.fired", data)
            await carry(work, claim)
            await self._record_usage(work, claim, step, run)
            claim.calls.results, claim.calls.steers = [], []
            if steers:
                await self._insert(work, claim, step, results, [])
                # A message placed meanwhile (by its mention) or changed into a non-steering one
                # is left.
                still = await db.fetch(
                    """SELECT id FROM messages WHERE id=ANY($1::uuid[]) AND thread_id=$2
                       AND position IS NULL AND shelved_at IS NULL AND steers AND NOT withheld
                       ORDER BY created_at,id FOR UPDATE""",
                    steers,
                    claim.thread,
                )
                await append_in_place(work, claim, [row["id"] for row in still])
                results = []
            stored = await self._insert(work, claim, step, results, reply)
            await work.commit()
        if stored is None or (step.quiet and is_silent_reply(reply)):
            claim.calls.announce = ("step.discarded", step.data)
        else:
            message = message_view(stored)
            message["runPrincipalUserId"] = claim.user
            claim.calls.announce = ("message.completed", {"message": jsonable_encoder(message)})
        if stored is not None:
            step.last = (step.id, reply)
            for part in reply:
                if part["type"] == "tool_call":
                    claim.calls.stored[str(part["call_id"])] = step.id
        step.next()

    @staticmethod
    async def _insert(
        work: TenantWork,
        claim: Claim,
        step: Step,
        results: list[dict[str, object]],
        reply: list[dict[str, object]],
    ) -> asyncpg.Record | None:
        """The round's results and the reply at the thread's end, in one statement. Answers the
        stored reply's row."""
        if not results and not reply:
            return None
        rows = await work.connection.fetch(
            """WITH given AS (
                 SELECT g.value AS part,g.ordinality AS k FROM jsonb_array_elements($7::jsonb)
                   WITH ORDINALITY g),
               results AS (
                 SELECT coalesce(jsonb_agg(CASE WHEN tc.id IS NULL THEN g.part ELSE
                     g.part||jsonb_build_object('is_error',tc.is_error,'result',tc.result) END
                   ORDER BY g.k),'[]'::jsonb) AS parts
                 FROM given g LEFT JOIN tool_calls tc ON tc.id=(g.part->>'tool_call_id')::uuid
                   AND tc.run_id=$6 AND tc.result IS NOT NULL
                 WHERE NOT EXISTS(SELECT 1 FROM messages m WHERE m.space_id=$2 AND m.run_id=$6
                   AND m.role='tool' AND m.parts @> jsonb_build_array(
                     jsonb_build_object('tool_call_id',g.part->>'tool_call_id')))),
               kept AS (
                 SELECT $9::uuid AS id,'tool' AS role,parts,NULL::text AS model,1 AS k
                 FROM results WHERE parts<>'[]'::jsonb
                 UNION ALL
                 SELECT $1,'assistant',$8::jsonb,coalesce(t.model,b.model),2
                 FROM threads t JOIN bots b ON b.id=t.bot_id
                 WHERE t.id=$4 AND b.id=$5 AND $8::jsonb<>'[]'::jsonb),
               last AS (
                 SELECT position,id FROM messages WHERE thread_id=$4 AND position IS NOT NULL
                   AND shelved_at IS NULL ORDER BY position DESC LIMIT 1)
               INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_bot_id,run_id,parts,parent_id,model)
               SELECT kept.id,$2,$3,$4,coalesce((SELECT position FROM last),0)
                   +row_number() OVER (ORDER BY kept.k),kept.role,$5,$6,kept.parts,
                 coalesce(lag(kept.id) OVER (ORDER BY kept.k),(SELECT id FROM last)),kept.model
               FROM kept RETURNING *""",
            step.id,
            claim.space,
            claim.audience,
            claim.thread,
            claim.bot,
            claim.run,
            json.dumps(results),
            json.dumps(reply),
            uuid7(),
        )
        return next((row for row in rows if row["role"] == "assistant"), None)

    @staticmethod
    async def _quote(
        work: TenantWork, claim: Claim, last: tuple[UUID, list[dict[str, object]]]
    ) -> None:
        """RunExecutor.ApplyReplyQuote: the message a reply_to call chose is quoted at the top
        of the run's last reply with words, which is announced again."""
        if not any(part["type"] == "text" and str(part["text"]).strip() for part in last[1]):
            return
        quote = await selected_quote(work, claim)
        if not quote:
            return
        row = await work.connection.fetchrow(
            "UPDATE messages SET parts=$2::jsonb||parts WHERE id=$1 RETURNING *",
            last[0],
            json.dumps(quote),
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
        moved: asyncpg.Record | None = None
        async with claim.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", claim.thread
            )
            row = await claim.lock(work)
            # What the run said and has not logged is written first: a call the model asked
            # for begins its step. Nothing after this begins one.
            await carry(work, claim)
            if step is not None:
                # Usage of a call whose reply was not stored (a stop cut it off).
                await self._record_usage(work, claim, step, row)
            calls, begin = claim.calls, claim.calls.begin_step
            calls.begin_step = calls.estimated = calls.store = None

            def begins_again() -> None:
                calls.begin_step = begin

            on_rollback(claim, begins_again)
            if row["cancel_requested_at"]:
                status, reason = "cancelled", "cancelled_by_user"
            elif checkpoint and status in {"waiting", "completed"}:
                # The run.waiting written below, in this transaction, closes the answers the
                # next execution hands over (RunExecutor.ReadLastApprovalRequests).
                await checkpoint.publish(work)
            if status == "waiting" and await work.connection.fetchval(
                """SELECT true FROM tool_calls
                WHERE run_id=$1 AND status='pending_approval'
                AND tool_name IN ('computer.handover','computer.ask_secret',
                                  'computer_handover','computer_ask_secret')""",
                claim.run,
            ):
                reason = "awaiting_takeover"
            if status != "waiting":
                await _end_reruns(work, claim)
            last = step.last if step else None
            ending = await settle_end(
                work, self.policy, row, claim.thread, status, last[1] if last else None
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
            # RunExecutor.Finish: the last stored reply is announced, and a step whose model
            # call a stop cut off is discarded with the words it said (RunSession.CloseOpenWork).
            await announce(work, claim)
            if step and step.begun:
                await append(work, claim, "step.discarded", step.data)
            if last and ending.discard_reply:
                # FinishQuietRoutine: a quiet routine's silent reply is removed.
                await work.connection.execute("DELETE FROM messages WHERE id=$1", last[0])
            elif last and status == "completed" and not claim.root:
                await self._quote(work, claim, last)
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
                   waiting_since=CASE WHEN $2='waiting' THEN now() END,
                   context_use=coalesce($5::jsonb,context_use) WHERE id=$1""",
                claim.run,
                status,
                reason,
                storable(json.dumps(error)) if error else None,
                json.dumps(asdict(step.context)) if step and step.context else None,
            )
            quotas = claim.calls.quotas
            if quotas and quotas.windows and quotas.generation:
                # Publish in the existing round trip, fenced to the login or key that made the call.
                moved = await work.connection.fetchrow(
                    """WITH shared AS (
                      UPDATE model_connections SET quota_windows=$4::jsonb
                      WHERE id=$2 AND secret_id=$3 AND $5::boolean
                        AND coalesce(quota_windows->>'checkedAt','') < $4::jsonb->>'checkedAt'
                    ), personal AS (
                      UPDATE model_connection_credentials SET quota_windows=$4::jsonb
                      WHERE model_connection_id=$2 AND quota_generation=$3 AND NOT $5::boolean
                        AND audience_user_id=$6 AND status='active'
                        AND coalesce(quota_windows->>'checkedAt','') < $4::jsonb->>'checkedAt'
                    ), moved AS (
                      UPDATE threads SET last_activity_at=now() WHERE id=$1
                      RETURNING project_id, audience_user_id
                    ), target AS (
                      SELECT p.id FROM projects p JOIN moved t
                        ON p.id=t.project_id AND t.audience_user_id=sys.everyone()
                      FOR NO KEY UPDATE OF p SKIP LOCKED
                    ), touched AS (
                      UPDATE projects SET last_moved_at=now() WHERE id IN (SELECT id FROM target)
                      RETURNING id
                    )
                    SELECT (SELECT project_id FROM moved) AS project_id,
                           (SELECT audience_user_id FROM moved) AS audience_user_id,
                           (SELECT id FROM touched) AS touched_project_id""",
                    claim.thread,
                    quotas.connection,
                    quotas.generation,
                    json.dumps(
                        {
                            "checkedAt": max(str(w["checkedAt"]) for w in quotas.windows.values()),
                            "windows": list(quotas.windows.values()),
                            "model": quotas.model,
                        }
                    ),
                    quotas.kind == "openai",
                    claim.user,
                )
            else:
                moved = await work.connection.fetchrow(
                    """WITH moved AS (
                      UPDATE threads SET last_activity_at=now() WHERE id=$1
                      RETURNING project_id, audience_user_id
                    ), target AS (
                      SELECT p.id FROM projects p JOIN moved t
                        ON p.id=t.project_id AND t.audience_user_id=sys.everyone()
                      FOR NO KEY UPDATE OF p SKIP LOCKED
                    ), touched AS (
                      UPDATE projects SET last_moved_at=now() WHERE id IN (SELECT id FROM target)
                      RETURNING id
                    )
                    SELECT (SELECT project_id FROM moved) AS project_id,
                           (SELECT audience_user_id FROM moved) AS audience_user_id,
                           (SELECT id FROM touched) AS touched_project_id""",
                    claim.thread,
                )
            if row["parent_run_id"] and status != "waiting":
                await append_note(work, claim.run)
            if status in {"failed", "cancelled"}:
                await expire(work, [claim.run])
                if not claim.root:
                    await place_trigger(work, row)
                    await finish_cancelled(self.pool, work, row, swept)
            settled = True
            if row["board_number"] is not None:
                settled = await board_runs.finish(
                    work,
                    row,
                    self.policy,
                    status,
                    reason or (str(error["code"]) if error else None),
                )
            await roll_up_usage(work, claim)
            if status != "waiting" and not claim.root:
                await queue_next(self.pool, work, claim)
            # A report is news of the conversation it was posted in. The queue below outlives the
            # run, so it gets the claim without the run's stream.
            told = replace(claim, stream=None, thread=ending.reported_in or claim.thread)
            await notify(work, told, "approval.waiting" if status == "waiting" else "run.finished")
            await work.commit()
        if moved is not None:
            await touch_contended_project(
                self.pool,
                claim.space,
                claim.user,
                moved["project_id"],
                moved["audience_user_id"],
                moved["touched_project_id"],
            )
        if row["board_number"] is not None and not settled:
            async with claim.begin(self.pool) as follow:
                fresh = await follow.connection.fetchrow(
                    "SELECT * FROM runs WHERE id=$1", claim.run
                )
                if fresh:
                    await board_runs.stopped(follow, fresh, nowait=False)
                await follow.commit()
        push_outreach(self.push, ending.delivery)
        if (
            self.push
            and not row["parent_run_id"]
            and row["trigger"] != "initiative"
            and not ending.unsaid
        ):
            self.push.submit(told, status)


def _joined(parts: list[dict[str, object]]) -> list[dict[str, object]]:
    """A reply's parts as MessageParts.ToMessage keeps them: the words of one kind that follow
    each other as one part."""
    joined: list[dict[str, object]] = []
    for part in parts:
        kind = part["type"]
        if kind in {"text", "reasoning"} and joined and joined[-1]["type"] == kind:
            joined[-1] = {**joined[-1], "text": str(joined[-1]["text"]) + str(part["text"])}
        elif kind not in {"text", "reasoning"} or part["text"]:
            joined.append(part)
    return joined


def _storable(reply: list[dict[str, object]]) -> list[dict[str, object]]:
    """The reply as the database can hold it, so what is stored, shown and handed on is one text."""
    encoded = json.dumps(reply)
    kept = storable(encoded)
    return reply if kept == encoded else cast("list[dict[str, object]]", json.loads(kept))


def _forgive(claim: Claim, step: Step) -> None:
    """Let go of everything the run still had to write, so that its end can be written."""
    if claim.stream is not None:
        # A root's end first writes the text of any run of its tree.
        claim.stream.forget(None if claim.root is None else claim.run)
    claim.calls.asked, claim.calls.announce, claim.calls.rerun = [], None, []
    step.usage = step.context = None


def _stopping() -> bool:
    """Whether this task is being cancelled, so an error in it may be only its cleanup's."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _stack(error: BaseException) -> str:
    """Where the error and its causes were raised, without their messages: an error nothing
    expected may quote a secret."""
    return "caused by\n".join(
        f"{type(seen).__name__}\n{''.join(traceback.format_tb(seen.__traceback__))}"
        for seen in causes(error)
    )


def _refusal(error: BaseException) -> Refused:
    """RunExecutor.WhyItStopped: the failure in the run's terms, and what the log keeps.

    A provider failure keeps its code and the adapter's sanitized words. A connection that
    cannot be set up keeps its own sentence, as ``ModelCredentialProblem.NotAvailable`` did.
    Anything else is this server's own fault: it is logged with its stack, and the person is
    told the run failed unexpectedly (``RunError("internal")``), never that their model
    connection is missing.
    """
    refused = _provider_refusal(error)
    if refused is None:
        _LOG.error("Run failed unexpectedly", exc_info=error)
        refused = Refused(*_INTERNAL)
    return refused


def _provider_refusal(error: BaseException) -> Refused | None:
    """What a model provider or its connection said, when that is what led to the error."""
    for seen in causes(error):
        if isinstance(seen, ProviderFailure):
            _LOG.warning(
                "Run failed at the model provider: %s (HTTP %s) %s",
                seen.kind,
                seen.status,
                seen.reason,
            )
            return Refused(seen.code, seen.message)
        if isinstance(seen, ProviderError):
            message = str(seen).strip()
            return Refused("model_unavailable", message or MODEL_UNAVAILABLE[1])
    return None
