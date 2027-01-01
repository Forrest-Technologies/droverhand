"""The API owns private input. Workers resume only with the filtered result."""

from __future__ import annotations

import asyncio
import json
import logging
from contextvars import Context
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.private_input.broker import Broker
from drover.private_input.scope import NAME, TOOL, Scope, question
from drover.rules.runtime import RuleRuntime
from drover.runs.screen import RUN_CLAIM_SEED, refresh_wait_reason
from drover.runs.signals import notify_decision
from drover.spaces import lock_membership
from drover.worker.guardrails import tool_rule
from drover.worker.ledger import Claim

_LOG = logging.getLogger(__name__)
# Only one private card may own a run, even across API processes.
_CARD_SEED = 0x44524F564552000E
# A pooled session can later own a different call on the same run.
_CALL_SEED = 0x44524F564552000F
_MAX_OPEN = 8
_PROMPT_MINUTES = 15


def binding(run: asyncpg.Record, call: asyncpg.Record, policy: Policy) -> Scope:
    prompt = question(json.loads(call["arguments"]), policy)
    if (
        not prompt
        or not call["approval_request_id"]
        or not call["model_call_id"]
        or call["tool_definition_hash"] != TOOL.definitionHash
        or call["thread_id"] != run["thread_id"]
        or call["run_id"] != run["id"]
        or call["audience_user_id"] != run["principal_user_id"]
        or run["root_run_id"] != run["id"]
        or run["parent_run_id"] is not None
        or run["trigger"] != "message"
        or run["board_number"] is not None
    ):
        raise Problem(409)
    return Scope(
        run["space_id"],
        run["principal_user_id"],
        run["thread_id"],
        run["id"],
        run["bot_id"],
        call["id"],
        call["model_call_id"],
        call["tool_id"],
        call["approval_request_id"],
        prompt,
    )


async def check(work: TenantWork, scope: Scope, policy: Policy) -> None:
    available = await work.connection.fetchval(
        """SELECT true FROM threads h JOIN bots b ON b.id=h.bot_id
           JOIN effective_grants($1) g ON g.tool_id=$2 AND g.effect IN ('allow','ask')
           JOIN tools t ON t.id=g.tool_id AND t.name=$3 AND t.source_kind='builtin'
             AND t.definition_hash=$4 AND t.state='available'
           WHERE h.id=$5 AND h.owner_user_id=$6 AND h.audience_user_id=$6 AND h.origin='chat'
             AND h.archived_at IS NULL AND b.id=$1 AND b.status='active'
             AND EXISTS(SELECT FROM run_events e WHERE e.run_id=$7
                AND e.type='tool.approval_requested' AND e.data->>'toolCallId'=$8
                AND e.data->>'inputBinding'=$9)
             AND NOT EXISTS (SELECT FROM tool_grants x JOIN bot_ancestors a ON a.ancestor_bot_id=x.bot_id
                WHERE a.descendant_bot_id=b.id AND x.tool_id=g.tool_id AND x.review_state<>'current')
           FOR SHARE OF b,t FOR KEY SHARE OF h""",
        scope.bot,
        scope.tool,
        NAME,
        TOOL.definitionHash,
        scope.thread,
        scope.user,
        scope.run,
        str(scope.call),
        scope.confirmation,
    )
    if not available:
        raise Problem(409)
    rules = await RuleRuntime(policy).load(work, scope.bot)
    claim = Claim(scope.run, scope.space, scope.user, "", 0, scope.thread, scope.bot, scope.user)
    args = await work.connection.fetchval(
        "SELECT arguments FROM tool_calls WHERE id=$1", scope.call
    )
    decision = await tool_rule(work, claim, rules, TOOL, json.loads(args))
    if decision and decision.effect != "ask":
        raise Problem(409)


async def locked(
    work: TenantWork, space: UUID, user: UUID, thread: UUID, call: UUID
) -> tuple[asyncpg.Record, asyncpg.Record]:
    await lock_membership(work, space, user)
    run = await work.connection.fetchrow(
        """SELECT r.* FROM runs r JOIN tool_calls c ON c.run_id=r.id
           JOIN threads h ON h.id=r.thread_id
           WHERE c.id=$1 AND r.thread_id=$2 AND c.thread_id=$2 AND r.principal_user_id=$3
             AND c.audience_user_id=$3 AND h.audience_user_id=$3 AND h.owner_user_id=$3
             AND r.bot_id=h.bot_id AND r.root_run_id=r.id AND r.space_id=$4
             AND c.tool_name='conversation_request_input'
           FOR UPDATE OF r""",
        call,
        thread,
        user,
        space,
    )
    if not run:
        raise Problem(404)
    row = await work.connection.fetchrow("SELECT * FROM tool_calls WHERE id=$1 FOR UPDATE", call)
    if not row or row["decided_by_user_id"] != user:
        raise Problem(404)
    return run, row


def state(call: asyncpg.Record) -> tuple[str, datetime | None]:
    data = json.loads(call["result"] or "{}")
    if call["status"] == "claimed":
        return data["status"], datetime.fromisoformat(data["expiresAt"])
    if call["status"] == "denied":
        return data.get("status", "cancelled"), None
    return data.get("status", "closed"), None


async def transition(
    work: TenantWork,
    run: asyncpg.Record,
    call: UUID,
    status: str,
    expiry: datetime | None = None,
    *,
    answer: str | None = None,
    build: str | None = None,
    owner: int | None = None,
) -> None:
    result = {"status": status}
    if owner is not None:
        result["owner"] = str(owner)
    if answer is not None:
        result["answer"] = answer
    if build is not None:
        result["build"] = build
    if expiry is not None:
        result["expiresAt"] = expiry.isoformat()
    await work.connection.execute(
        """UPDATE tool_calls SET status=$2::text,result=CASE
           WHEN $2='claimed' AND status='claimed' THEN $3::jsonb||jsonb_build_object('owner',result->>'owner')
           ELSE $3::jsonb END,
           started_at=CASE WHEN $2='claimed' THEN clock_timestamp() ELSE started_at END
           WHERE id=$1""",
        call,
        "claimed" if expiry else "approved",
        json.dumps(result),
    )
    if status == "pending" or expiry is None:
        await refresh_wait_reason(work, run["id"])
    await notify_decision(work, run)


class PrivateInputs:
    def __init__(self, auth: Authentication, pool: DatabasePool, policy: Policy) -> None:
        self.auth = auth
        self.pool = pool
        self.policy = policy
        self.broker = Broker()
        self._sessions: asyncpg.Pool[asyncpg.Record] | None = None
        self._opening = asyncio.Lock()
        self._watchers: set[asyncio.Task[None]] = set()
        self._deliveries: set[asyncio.Task[None]] = set()

    def dispatch(
        self, scope: Scope, identity: Identity, expiry: datetime, answer: str | None
    ) -> None:
        # Only the local process that sealed the value schedules its use. Detach the
        # request context so the HTTP body can be released before any network wait.
        task = asyncio.create_task(self.deliver(scope, identity, expiry, answer), context=Context())
        self._deliveries.add(task)
        task.add_done_callback(self._deliveries.discard, context=Context())

    async def close(self) -> None:
        self.broker.close()
        tasks = self._watchers | self._deliveries
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def open(self, work: TenantWork, run: asyncpg.Record, call: asyncpg.Record) -> None:
        scope = binding(run, call, self.policy)
        await check(work, scope, self.policy)
        async with self._opening:
            if self._sessions is None:
                self._sessions = await self.pool.side_pool(_MAX_OPEN)
        sessions = self._sessions
        try:
            async with asyncio.timeout(2):
                connection = await sessions.acquire()
        except TimeoutError:
            raise Problem(503) from None
        try:
            if not await connection.fetchval(
                """SELECT pg_try_advisory_lock(hashtextextended($1::text,$2))
                      AND pg_try_advisory_lock_shared(hashtextextended($1::text,$3))
                      AND pg_try_advisory_lock(hashtextextended($4::text,$5))""",
                str(scope.run),
                _CARD_SEED,
                RUN_CLAIM_SEED,
                str(scope.call),
                _CALL_SEED,
            ):
                raise Problem(409, "Finish the other private request in this run first.")
            expiry = datetime.now(UTC) + timedelta(minutes=_PROMPT_MINUTES)
            await transition(
                work, run, scope.call, "pending", expiry, owner=connection.get_server_pid()
            )
            # The watcher opens its own short scopes, never inheriting this transaction.
            task = asyncio.create_task(self._watch(scope, sessions, connection), context=Context())
            self._watchers.add(task)
            task.add_done_callback(self._watchers.discard, context=Context())
        except BaseException:
            await sessions.release(connection)
            raise

    async def _watch(
        self,
        scope: Scope,
        sessions: asyncpg.Pool[asyncpg.Record],
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    ) -> None:
        try:
            async with asyncio.timeout((_PROMPT_MINUTES + 1) * 60):
                while not connection.is_closed():
                    await asyncio.sleep(1)
                    async with self.begin(scope) as work:
                        run, call = await locked(
                            work, scope.space, scope.user, scope.thread, scope.call
                        )
                        if (
                            call["status"] != "claimed"
                            or run["status"] != "waiting"
                            or run["cancel_requested_at"]
                        ):
                            return
                        if await self.verify(work, run, call) != scope:
                            return
                        phase, expiry = state(call)
                        if expiry and datetime.now(UTC) >= expiry:
                            await transition(work, run, scope.call, "expired")
                        elif phase != "pending" and datetime.now(UTC) >= call[
                            "started_at"
                        ] + timedelta(seconds=30):
                            await transition(work, run, scope.call, "unavailable")
                        else:
                            continue
                        await work.commit()
                        return
        except Exception:  # noqa: BLE001 - never log provider data or block recovery.
            # The next worker can settle an abandoned claim without replaying the input.
            _LOG.warning("A private input wait ended before settlement")
        finally:
            self.broker.drop(scope)
            await sessions.release(connection)

    def begin(self, scope: Scope) -> TenantWork:
        return TenantScope(self.pool.raw_pool, TenantContext(scope.space, scope.user)).begin()

    async def verify(self, work: TenantWork, run: asyncpg.Record, call: asyncpg.Record) -> Scope:
        if (
            run["status"] != "waiting"
            or run["cancel_requested_at"]
            or call["status"] != "claimed"
            or not await work.connection.fetchval(
                """SELECT count(*)=3 FROM pg_locks JOIN (VALUES
                     (hashtextextended($1::text,$2), 'ExclusiveLock'),
                     (hashtextextended($1::text,$3), 'ShareLock'),
                     (hashtextextended($5::text,$6), 'ExclusiveLock')
                   ) AS required(key, lock_mode) ON mode=lock_mode
                   WHERE locktype='advisory' AND granted AND pid=$4 AND objsubid=1
                     AND classid::bigint=(key>>32 & 4294967295) AND objid::bigint=(key & 4294967295)
                     AND database=(SELECT oid FROM pg_database WHERE datname=current_database())""",
                str(run["id"]),
                _CARD_SEED,
                RUN_CLAIM_SEED,
                int(json.loads(call["result"])["owner"]),
                str(call["id"]),
                _CALL_SEED,
            )
        ):
            raise Problem(409)
        scope = binding(run, call, self.policy)
        await check(work, scope, self.policy)
        return scope

    async def deliver(
        self,
        scope: Scope,
        identity: Identity,
        expiry: datetime,
        answer: str | None,
    ) -> None:
        try:
            async with asyncio.timeout(25):
                async with self.begin(scope) as work:
                    run, call = await locked(
                        work, scope.space, scope.user, scope.thread, scope.call
                    )
                    if (
                        state(call) != ("submitted", expiry)
                        or await self.verify(work, run, call) != scope
                        or identity.user_id != scope.user
                        or not await self.auth.accounts.lock_current(work, identity)
                    ):
                        return
                    if datetime.now(UTC) >= expiry:
                        await transition(work, run, scope.call, "expired")
                        await work.commit()
                        return
                    # The committed change wins against revocation on every API replica.
                    await transition(work, run, scope.call, "consuming", expiry)
                    await work.commit()
                build = await self.broker.use(scope, expiry) if scope.prompt.repository else None
                async with self.begin(scope) as work:
                    run, call = await locked(
                        work, scope.space, scope.user, scope.thread, scope.call
                    )
                    if (
                        state(call) != ("consuming", expiry)
                        or await self.verify(work, run, call) != scope
                    ):
                        return
                    status = build if build in {"unavailable", "expired"} else "used"
                    await transition(work, run, scope.call, status, answer=answer, build=build)
                    await work.commit()
        except Exception:  # noqa: BLE001 - never log provider data or block recovery.
            _LOG.warning("Private input delivery could not be confirmed")
        finally:
            self.broker.drop(scope)
