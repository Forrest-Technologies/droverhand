"""Reserve a model call while the claim is live, without holding a connection during inference."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal

from agent_framework import ChatContext, ChatMiddleware

from drover.agents.events import UsageRecorded
from drover.data import DatabasePool
from drover.limits import Limits, RunLimit, Selection
from drover.policy import Policy
from drover.schedules import InitiativeDispatcher
from drover.worker.ledger import Claim


@dataclass(frozen=True, slots=True)
class MeteredUsage(UsageRecorded):
    selected: Selection


class Meter(ChatMiddleware):
    def __init__(
        self, pool: DatabasePool, claim: Claim, policy: Policy, selected: Selection
    ) -> None:
        self.pool = pool
        self.claim = claim
        self.policy = policy
        self.selected = selected

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        c = self.claim
        async with c.begin(self.pool) as work:
            run = await c.lock(work)
            db = work.connection
            row = await db.fetchrow(
                """SELECT b.run_limits,s.settings,t.title FROM bots b
                JOIN spaces s ON b.space_id=s.id JOIN memberships m ON s.id=m.space_id AND m.user_id=$2
                JOIN threads t ON t.id=$3 AND t.bot_id=b.id
                JOIN model_connections mc ON mc.id=coalesce(t.model_connection_id,b.model_connection_id)
                WHERE b.id=$1 AND b.status='active' AND mc.id=$4 AND coalesce(t.model,b.model)=$5""",
                c.bot,
                c.user,
                c.thread,
                self.selected.connection,
                self.selected.model,
            )
            if not row or run["cancel_requested_at"]:
                raise RunLimit("unavailable")
            limits = Limits.resolve(self.policy, row["settings"], row["run_limits"])
            usage = json.loads(run["usage"], parse_float=Decimal)
            made = usage.get("model_calls", 0)
            if made >= limits.steps:
                raise RunLimit("step_limit")
            if usage.get("input_tokens", 0) + usage.get("output_tokens", 0) >= limits.tokens:
                raise RunLimit("token_limit")
            if made - usage.get("metered_calls", 0) >= limits.unmetered and made:
                raise RunLimit("unmetered_limit")
            tree_cost = await db.fetchval(
                "SELECT coalesce(sum((usage->>'cost')::numeric),0) FROM runs WHERE root_run_id=$1",
                run["root_run_id"],
            )
            if Decimal(tree_cost) * 100 >= limits.cents:
                raise RunLimit("cost_limit")
            await db.execute(
                "UPDATE runs SET usage=usage||jsonb_build_object('model_calls',$2::int) WHERE id=$1",
                c.run,
                made + 1,
            )
            await work.commit()
        if run["trigger"] == "initiative" and not await InitiativeDispatcher(
            self.pool, self.policy
        ).recheck_before_inference(c.space, c.bot, c.user, brief=row["title"] == "Morning brief"):
            raise RunLimit("initiative_disabled")
        await call_next()
