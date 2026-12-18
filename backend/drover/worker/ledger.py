"""Durable run ownership. Every write is fenced by worker and attempt."""

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.runs.signals import RUN_CHANNEL, USER_CHANNEL


class LeaseLost(RuntimeError):
    """An expired or replaced worker cannot commit any more effects."""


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

    def begin(self, pool: DatabasePool) -> TenantWork:
        return TenantScope(pool.raw_pool, TenantContext(self.space, self.user)).begin()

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
            """SELECT * FROM runs WHERE id=$1 AND lease_owner=$2 AND attempt=$3 AND status='running'
               AND lease_expires_at>clock_timestamp() AND principal_user_id=$4 FOR UPDATE""",
            self.run,
            self.owner,
            self.attempt,
            self.user,
        )
        if not row:
            raise LeaseLost()
        return row

    async def renew(self, pool: DatabasePool) -> bool:
        async with self.begin(pool) as work:
            row = await self.lock(work)
            await work.connection.execute(
                "UPDATE runs SET lease_expires_at=now()+interval '45 seconds' WHERE id=$1", self.run
            )
            await work.commit()
            return row["cancel_requested_at"] is None


async def claim_next(pool: DatabasePool) -> Claim | None:
    owner = f"python-{uuid4().hex}"
    async with TenantScope(pool.raw_pool, TenantContext()).begin() as work:
        claimed = await work.connection.fetchrow("SELECT * FROM sys.claim_runs($1,1)", owner)
        await work.commit()
    if not claimed:
        return None
    space, user, run = claimed["space_id"], claimed["principal_user_id"], claimed["run_id"]
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        row = await work.connection.fetchrow(
            """SELECT r.thread_id,r.bot_id,r.attempt,t.audience_user_id FROM runs r
               JOIN threads t ON t.id=r.thread_id WHERE r.id=$1 AND r.lease_owner=$2
               AND r.status='running'""",
            run,
            owner,
        )
        if not row:
            raise LeaseLost()
        return Claim(
            run,
            space,
            user,
            owner,
            row["attempt"],
            row["thread_id"],
            row["bot_id"],
            row["audience_user_id"],
        )


async def append(work: TenantWork, claim: Claim, kind: str, data: dict[str, object]) -> None:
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
        json.dumps(data, default=str, allow_nan=False),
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
