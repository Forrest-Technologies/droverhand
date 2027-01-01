"""Durable run ownership. Every write is fenced by worker and attempt."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork, storable
from drover.providers.quotas import Quotas
from drover.runs.signals import RUN_CHANNEL, USER_CHANNEL

if TYPE_CHECKING:
    from drover.worker.stream import RunStream


class LeaseLost(RuntimeError):
    """An expired or replaced worker cannot commit any more effects."""


@dataclass(frozen=True, slots=True)
class LeaseState:
    held: bool
    cancel_requested: bool


@dataclass(frozen=True, slots=True)
class Claimed:
    """What sys.claim_runs hands out: ids only. The rows are read inside the run's own space."""

    run: UUID
    space: UUID
    user: UUID


@dataclass(slots=True)
class CallLog:
    """RunSession's tool call states for one execution of a run, shared by everything that
    writes the run's tool events, so each event is said once and in the order it happened."""

    # RunExecutor.ExecuteSession: the calls an earlier execution's log holds tool.requested for,
    # by tool_calls id (RunSession.MarkRequested).
    before: frozenset[UUID] = frozenset()
    quotas: Quotas | None = None
    # tool.requested events of calls the model asked for, waiting for the run's next write.
    asked: list[dict[str, object]] = field(default_factory=list)
    # Model call ids requested, and completed, by this execution (TryMarkRequested/Completed).
    requested: set[str] = field(default_factory=set)
    # A sibling tool read outside text while a batch's approvals were being prepared.
    read_outside: bool = False
    completed: set[str] = field(default_factory=set)
    # Calls an earlier execution started and a stop cut off, whose tool may run again: their
    # tool_calls ids, for the governor to run again before the model's turn
    # (PostgresChatHistoryProvider.LoadAndRepair: FindToolToRunAgain).
    rerun: list[UUID] = field(default_factory=list)
    # The results the framework handed the model since its last call returned, in order, as
    # message parts: stored with the next call's reply (StoreChatHistoryAsync stores the
    # request's tool results, the row's preferred: ToolCallLedger.PreferRows).
    results: list[dict[str, object]] = field(default_factory=list)
    # The steering messages the model call in flight read, placed when it returns, between the
    # round's results and the reply (StoreChatHistoryAsync).
    steers: list[UUID] = field(default_factory=list)
    # The stored reply that holds each call the model asked for, by model call id.
    stored: dict[str, UUID] = field(default_factory=dict)
    # The stored reply's message.completed (or step.discarded), written before the next thing
    # the run does (RunSession.AnnounceStoredMessage): a call's decision, the next step, or the end.
    announce: tuple[str, dict[str, object]] | None = None
    # The execution's step while its step.started is not in the log: answers that event once
    # (RunSession.BeginStep writes it before the model call, so it comes before anything the
    # call writes). None when there is no step to begin.
    step_number: Callable[[], int] = field(default=lambda: 1, repr=False)
    begin_step: Callable[[], dict[str, object] | None] | None = None
    # Told each model call's estimate before the call, for that step.started.
    estimated: Callable[[int, bool], None] | None = None
    # Stores a model call's reply, as message parts, when the call returns.
    store: Callable[[list[dict[str, object]]], Awaitable[None]] | None = None
    # The rule.fired events of the rules about replies that applied to the reply being stored,
    # written before its words are shown (ReplyRules: RunRules.Check).
    fired: list[dict[str, object]] = field(default_factory=list)
    # The run's end when a rule about replies stopped it (RunSession.EndByRule): the reply is
    # shown as the rule left it and not stored. The first rule to end it is the one reported.
    ended: Exception | None = None
    # What the run's calls to the memory service change about its stored status, written after the
    # run: True when it answers again, False when it stopped, None when the status is right.
    memory_working: bool | None = None
    # The provider that received this execution's messages. Usage may be missing
    # or may include a different model that generated a picture.
    reply_model: tuple[UUID, str] | None = None


@dataclass(frozen=True, slots=True)
class Claim:
    run: UUID
    space: UUID
    user: UUID
    owner: str
    attempt: int
    thread: UUID
    bot: UUID
    audience: UUID
    root: UUID | None = None
    board_work: bool = field(default=False, kw_only=True)
    # The tree's event writer while a runner executes it. Not part of the claim's identity.
    stream: "RunStream | None" = field(default=None, compare=False, repr=False)
    # RunExecutor.Arrived: once the run has taken a step, only the messages this execution
    # placed are new, so only they are checked on arrival. None until the first step.
    placed: tuple[UUID, ...] | None = field(default=None, compare=False, repr=False)
    # What this execution's log says about the run's tool calls (RunSession's call states).
    calls: CallLog = field(default_factory=CallLog, compare=False, repr=False)

    def scope(self, pool: DatabasePool) -> TenantScope:
        context = TenantContext(self.space, self.user)
        if self.stream is not None:
            return self.stream.scope(context)
        return TenantScope(pool.raw_pool, context)

    def begin(self, pool: DatabasePool) -> TenantWork:
        return self.scope(pool).begin()

    async def lock(self, work: TenantWork) -> asyncpg.Record:
        if self.root and not await work.connection.fetchval(
            """SELECT true FROM runs WHERE id=$1 AND status='running'
            AND lease_owner=$2 AND attempt=$3 AND principal_user_id=$4 AND lease_expires_at>clock_timestamp()
            AND cancel_requested_at IS NULL FOR UPDATE""",
            self.root,
            self.owner,
            self.attempt,
            self.user,
        ):
            raise LeaseLost()
        row = await work.connection.fetchrow(
            # started_by_tool is the tool whose call made this run, which decides what a lookup
            # may do. It is read from the call itself, so an execution that resumes finds the same.
            """SELECT *,(SELECT c.tool_name FROM tool_calls c WHERE c.id=runs.parent_tool_call_id
                 AND c.run_id=runs.parent_run_id AND c.child_run_id=runs.id)
                 AS started_by_tool FROM runs
               WHERE id=$1 AND lease_owner=$2 AND attempt=$3 AND status='running'
               AND lease_expires_at>clock_timestamp() AND principal_user_id=$4 FOR UPDATE""",
            self.run,
            self.owner,
            self.attempt,
            self.user,
        )
        if not row:
            raise LeaseLost()
        return row

    async def read_lease(self, pool: DatabasePool, *, renew: bool) -> LeaseState:
        """Whether this worker still holds the run, and whether a stop was requested of it.

        A plain read takes no row lock. A renewal pushes the lease out in the same statement.
        A child is held while its root is, and stops being held once its root is being stopped.
        """
        async with self.begin(pool) as work:
            if self.root:
                row = await work.connection.fetchrow(
                    _RENEW_CHILD if renew else _READ_CHILD,
                    self.run,
                    self.owner,
                    self.attempt,
                    self.user,
                    self.root,
                )
            else:
                row = await work.connection.fetchrow(
                    _RENEW_ROOT if renew else _READ_ROOT,
                    self.run,
                    self.owner,
                    self.attempt,
                    self.user,
                )
            await work.commit()
        return LeaseState(bool(row and row["held"]), bool(row and row["cancel"]))

    async def release(self, pool: DatabasePool) -> None:
        """Give the lease up at once, so another worker takes the run without waiting it out."""
        async with self.begin(pool) as work:
            await work.connection.execute(
                """UPDATE runs SET lease_expires_at=now()-interval '1 second'
                   WHERE id=$1 AND lease_owner=$2 AND attempt=$3 AND status='running'""",
                self.run,
                self.owner,
                self.attempt,
            )
            await work.commit()


_HELD = "status='running' AND lease_owner=$2 AND attempt=$3 AND principal_user_id=$4"
_ROOT_HELD = """EXISTS(SELECT 1 FROM runs root WHERE root.id=$5 AND root.status='running'
    AND root.lease_owner=$2 AND root.attempt=$3 AND root.principal_user_id=$4
    AND root.cancel_requested_at IS NULL)"""
_READ_ROOT = (
    f"SELECT {_HELD} AS held,cancel_requested_at IS NOT NULL AS cancel FROM runs WHERE id=$1"  # noqa: S608
)
_RENEW_ROOT = f"""UPDATE runs SET lease_expires_at=now()+interval '45 seconds'
    WHERE id=$1 AND {_HELD} RETURNING true AS held,cancel_requested_at IS NOT NULL AS cancel"""  # noqa: S608
_READ_CHILD = f"""SELECT {_HELD} AND {_ROOT_HELD} AS held,cancel_requested_at IS NOT NULL AS cancel
    FROM runs WHERE id=$1"""  # noqa: S608
# The reference keeps no lease on a child. This port's fences read the child's own expiry.
_RENEW_CHILD = f"""UPDATE runs SET lease_expires_at=now()+interval '45 seconds'
    WHERE id=$1 AND {_HELD} AND {_ROOT_HELD}
    RETURNING true AS held,cancel_requested_at IS NOT NULL AS cancel"""  # noqa: S608


async def claim_runs(pool: DatabasePool, owner: str, limit: int) -> list[Claimed]:
    """Claim up to ``limit`` root runs for ``owner``. Every call writes one audit row."""
    async with TenantScope(pool.raw_pool, TenantContext()).begin() as work:
        rows = await work.connection.fetch(
            "SELECT run_id,space_id,principal_user_id FROM sys.claim_runs($1,$2)", owner, limit
        )
        await work.commit()
    return [Claimed(row["run_id"], row["space_id"], row["principal_user_id"]) for row in rows]


async def load_claim(pool: DatabasePool, claimed: Claimed, owner: str) -> Claim:
    async with TenantScope(
        pool.raw_pool, TenantContext(claimed.space, claimed.user)
    ).begin() as work:
        row = await work.connection.fetchrow(
            """SELECT r.thread_id,r.bot_id,r.attempt,t.audience_user_id,r.board_number FROM runs r
               JOIN threads t ON t.id=r.thread_id WHERE r.id=$1 AND r.lease_owner=$2
               AND r.status='running'""",
            claimed.run,
            owner,
        )
    if not row:
        raise LeaseLost()
    return Claim(
        claimed.run,
        claimed.space,
        claimed.user,
        owner,
        row["attempt"],
        row["thread_id"],
        row["bot_id"],
        row["audience_user_id"],
        board_work=row["board_number"] is not None,
    )


async def claim_next(pool: DatabasePool) -> Claim | None:
    owner = f"python-{uuid4().hex}"
    claimed = await claim_runs(pool, owner, 1)
    return await load_claim(pool, claimed[0], owner) if claimed else None


async def append(work: TenantWork, claim: Claim, kind: str, data: dict[str, object]) -> None:
    """Add an event to the run's log. Model text still buffered for the tree is written first,
    then the tool.requested of every call the model asked for since the last write: the
    reference writes those as the model asks (AgentEventTranslator), so they come before
    anything that happens after."""
    await carry(work, claim)
    await write_event(work, claim, kind, data)


async def carry(work: TenantWork, claim: Claim) -> None:
    """Write what the run has said and not logged yet: buffered model text, then the calls the
    model asked for since the last write."""
    if claim.stream is not None:
        await claim.stream.carry(work, claim)
    if claim.calls.asked:
        await begin_step(work, claim)
        for requested in take_asked(claim):
            await write_event(work, claim, "tool.requested", requested)


def take_asked(claim: Claim) -> list[dict[str, object]]:
    """The tool.requested events waiting, for the open transaction to write."""
    calls = claim.calls
    asked, calls.asked = calls.asked, []

    def owe() -> None:
        # Another call may have been asked for meanwhile: it comes after these.
        calls.asked = asked + calls.asked

    on_rollback(claim, owe)
    return asked


def on_rollback(claim: Claim, undo: Callable[[], None]) -> None:
    """Run ``undo`` if the claim's open transaction is not committed: what it took from memory to
    write is then still owed. A claim outside a runner has no such memory."""
    if claim.stream is not None:
        claim.stream.on_rollback(undo)


async def begin_step(work: TenantWork, claim: Claim) -> None:
    """step.started for the execution's step, once, before the first thing its model call
    writes: a call it asked for, its usage, or a call held for a person."""
    begin = claim.calls.begin_step
    started = begin() if begin is not None else None
    if started is not None:
        await announce(work, claim)
        await write_event(work, claim, "step.started", started)


async def announce(work: TenantWork, claim: Claim) -> None:
    """RunSession.AnnounceStoredMessage: the reply the last model call stored is announced
    once, before the next thing the run does."""
    calls = claim.calls
    pending, calls.announce = calls.announce, None
    if pending is not None:

        def owe() -> None:
            calls.announce = calls.announce or pending

        on_rollback(claim, owe)
        if claim.stream is not None:
            await claim.stream.carry(work, claim)
        await write_event(work, claim, *pending)


async def write_event(work: TenantWork, claim: Claim, kind: str, data: dict[str, object]) -> None:
    """Add one event. A character the database cannot hold, which a model or a tool may say, is
    replaced: it must not end the run."""
    if claim.root:
        await claim.lock(work)
    # Keep sequence allocation, the event and the commit-time wakeup in one round trip.
    inserted = await work.connection.fetchval(
        """WITH allocated AS (
              UPDATE runs SET last_event_seq=last_event_seq+1
              WHERE id=$1 AND status='running' AND lease_owner=$2 AND attempt=$3
                AND lease_expires_at>clock_timestamp() RETURNING last_event_seq
           ), written AS (
              INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
              SELECT $4,$1,last_event_seq,$5,$6,$7,$8,$9::jsonb FROM allocated RETURNING seq
           )
           SELECT seq,pg_notify($10,$11) FROM written""",
        claim.root or claim.run,
        claim.owner,
        claim.attempt,
        claim.space,
        claim.run,
        claim.thread,
        claim.audience,
        kind,
        storable(json.dumps(data, default=str, allow_nan=False)),
        RUN_CHANNEL,
        (claim.root or claim.run).hex,
    )
    if not inserted:
        raise LeaseLost()


async def roll_up_usage(work: TenantWork, claim: Claim) -> None:
    # Recompute from each run's own usage. A waiting child can finish in a later
    # attempt, so incrementing ancestor totals would count prior turns twice.
    await work.connection.execute(
        """WITH RECURSIVE ancestors(id,parent_run_id) AS (
               SELECT id,parent_run_id FROM runs WHERE id=$1
               UNION
               SELECT r.id,r.parent_run_id FROM runs r JOIN ancestors a ON a.parent_run_id=r.id
                   WHERE r.root_run_id=$2
           ), subtree(ancestor,id) AS (
               SELECT id,id FROM ancestors
               UNION
               SELECT s.ancestor,r.id FROM subtree s JOIN runs r ON r.parent_run_id=s.id
                   WHERE r.root_run_id=$2
           ), totals AS (
               SELECT s.ancestor,jsonb_build_object(
                     'input_tokens',coalesce(sum((usage->>'input_tokens')::bigint),0),
                     'output_tokens',coalesce(sum((usage->>'output_tokens')::bigint),0),
                     'cached_tokens',coalesce(sum((usage->>'cached_tokens')::bigint),0),
                     'cost',coalesce(sum((usage->>'cost')::numeric),0)) AS value
               FROM subtree s JOIN runs ON runs.id=s.id GROUP BY s.ancestor
           )
           UPDATE runs r SET subtree_usage=totals.value FROM totals WHERE r.id=totals.ancestor""",
        claim.run,
        claim.root or claim.run,
    )


async def notify(work: TenantWork, claim: Claim, kind: str) -> None:
    payload = {
        "spaceId": claim.space.hex,
        "userId": claim.user.hex,
        "threadId": str(claim.thread),
        "runId": str(claim.run),
        "kind": kind,
    }
    await work.connection.execute("SELECT pg_notify($1,$2)", USER_CHANNEL, json.dumps(payload))
