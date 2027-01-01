"""Reserve a model call while the claim is live, without holding a connection during inference."""

import json
from dataclasses import dataclass
from decimal import Decimal

from drover.agents.events import UsageRecorded
from drover.agents.fitting import RunBudget
from drover.data import DatabasePool
from drover.limits import Limits, RunLimit, Selection
from drover.policy import UNLIMITED, Policy
from drover.schedules import InitiativeDispatcher
from drover.worker.delegation import MIXED_TREE_COST
from drover.worker.ledger import Claim


@dataclass(frozen=True, slots=True)
class MeteredUsage(UsageRecorded):
    selected: Selection


class Refused(RunLimit):
    """Why a model call was refused, with the code and sentence the run's error keeps.

    A limit is also the run's status reason and says what was used and what is allowed. Any other
    refusal is an error alone: the run's status reason stays empty. `str()` is the code.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        kind: str | None = None,
        used: int = 0,
        cap: int = 0,
        is_reason: bool = False,
        status: str = "failed",
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status
        self.status_reason = code if kind is not None or is_reason else None
        self.limit = {"kind": kind, "used": used, "cap": cap} if kind is not None else None

    @property
    def error(self) -> dict[str, object]:
        """The run's error as it is stored: code, message, and the limit when one was reached."""
        found: dict[str, object] = {"code": self.code, "message": self.message}
        return found | {"limit": self.limit} if self.limit else found


BOT_UNAVAILABLE = ("bot_unavailable", "This bot is paused or removed, so it cannot answer.")
THREAD_NOT_VISIBLE = (
    "thread_not_visible",
    "The run's thread is no longer visible to the person it acts for.",
)
MODEL_UNAVAILABLE = (
    "model_unavailable",
    "The bot's model connection is missing or this server has no adapter for it.",
)
_LIMITS_HINT = "The limit is in the bot's settings, under Limits."


class Meter:
    def __init__(
        self, pool: DatabasePool, claim: Claim, policy: Policy, selected: Selection
    ) -> None:
        self.pool = pool
        self.claim = claim
        self.policy = policy
        self.selected = selected
        self.steering = False
        self.budget: RunBudget | None = None

    async def before_inference(self) -> None:
        c = self.claim
        async with c.begin(self.pool) as work:
            run = await c.lock(work)
            db = work.connection
            # One read says which of the things a call needs is gone, so the run's error can.
            row = await db.fetchrow(
                """SELECT b.run_limits,s.settings,b.status='active' AS bot_active,
                  m.user_id IS NOT NULL AND t.id IS NOT NULL AS visible,
                  mc.id IS NOT DISTINCT FROM $4 AND coalesce(t.model,b.model)=$5 AS model_kept,
                  CASE WHEN (SELECT count(DISTINCT upper(u.currency))>1
                    FROM usage_records u
                    WHERE u.space_id=b.space_id AND u.root_run_id=$6 AND u.cost>0)
                  THEN NULL ELSE (SELECT coalesce(sum((r.usage->>'cost')::numeric),0) FROM runs r
                    WHERE r.space_id=b.space_id AND r.root_run_id=$6) END AS tree_cost,
                  EXISTS(SELECT FROM messages p WHERE p.space_id=b.space_id AND p.thread_id=$3
                    AND p.position IS NULL AND p.shelved_at IS NULL AND p.steers
                    AND p.author_user_id=$2 AND NOT p.withheld) AS steering,
                  EXISTS(SELECT FROM runs root WHERE root.id=$6
                    AND root.trigger='initiative') AS unasked
                FROM bots b JOIN spaces s ON b.space_id=s.id
                LEFT JOIN memberships m ON s.id=m.space_id AND m.user_id=$2
                LEFT JOIN threads t ON t.id=$3 AND t.bot_id=b.id
                LEFT JOIN model_connections mc
                  ON mc.id=coalesce(t.model_connection_id,b.model_connection_id)
                WHERE b.id=$1""",
                c.bot,
                c.user,
                c.thread,
                self.selected.connection,
                self.selected.model,
                run["root_run_id"],
            )
            from drover import board_runs

            if run["cancel_requested_at"] or (
                run["board_number"] is not None
                and not await board_runs.current(work, run, self.policy)
            ):
                raise Refused(
                    "cancelled_by_user",
                    "The run was cancelled.",
                    is_reason=True,
                    status="cancelled",
                )
            if not row or not row["bot_active"]:
                raise Refused(*BOT_UNAVAILABLE)
            if not row["visible"]:
                raise Refused(*THREAD_NOT_VISIBLE)
            if not row["model_kept"]:
                raise Refused(*MODEL_UNAVAILABLE)
            limits = Limits.resolve(self.policy, row["settings"], row["run_limits"])
            usage = json.loads(run["usage"], parse_float=Decimal)
            made = usage.get("model_calls", 0)
            if made >= limits.steps:
                raise Refused(
                    "step_limit",
                    f"This work stopped after {limits.steps} model calls, the most it may make. "
                    + _LIMITS_HINT,
                    kind="model_calls",
                    used=made,
                    cap=limits.steps,
                )
            tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
            if tokens >= limits.tokens:
                raise Refused(
                    "token_limit",
                    f"This work stopped after it used {tokens:,} tokens. "
                    f"It may use {limits.tokens:,}. " + _LIMITS_HINT,
                    kind="tokens",
                    used=tokens,
                    cap=limits.tokens,
                )
            unmetered = limits.unmetered_used(usage)
            if limits.unmetered_exhausted(usage):
                raise Refused(
                    "unmetered_call_limit",
                    f"This work stopped after {unmetered} model calls that reported no token "
                    "use. Set a model-call limit for the bot, or ask the operator to raise "
                    "this one.",
                    kind="unmetered_model_calls",
                    used=unmetered,
                    cap=limits.unmetered,
                )
            # Run totals have no currency. Check the tree's charges before summing those
            # totals, including when a single run has used more than one currency.
            tree_cost = row["tree_cost"]
            if limits.cents != UNLIMITED:
                if tree_cost is None:
                    raise Refused("budget_exceeded", MIXED_TREE_COST, is_reason=True)
                if tree_cost * 100 >= limits.cents:
                    raise Refused(
                        "budget_exceeded",
                        f"This chain of tasks has spent its budget: it cost {tree_cost:.2f}, and "
                        f"MaxDelegationTreeCostCents is {limits.cents}. " + _LIMITS_HINT,
                        kind="cost",
                        used=int(tree_cost * 100),
                        cap=limits.cents,
                    )
            # Whether the person sent a message to steer the run, picked up before this call
            # (PostgresChatHistoryProvider.ListSteering). It rides on the read above through
            # ix_messages_space_id_thread_id_position, where waiting messages have no position.
            self.steering = bool(row["steering"])
            self.budget = RunBudget(
                made, limits.steps, tokens, limits.tokens, unmetered, limits.unmetered
            )
            await db.execute(
                "UPDATE runs SET usage=usage||jsonb_build_object('model_calls',$2::int) WHERE id=$1",
                c.run,
                made + 1,
            )
            await work.commit()
        if not row["unasked"]:
            return
        stop = await InitiativeDispatcher(self.pool, self.policy).stop_before_inference(
            c.space, c.bot if run["trigger"] == "initiative" else None, c.user
        )
        if stop == "off":
            raise Refused(
                "initiative_off",
                "Initiative is off or paused for this person, so the planning pass did not run.",
            )
        if stop == "currency_mismatch":
            raise Refused(
                "initiative_currency_mismatch",
                "Background work paused because today's paid usage spans multiple currencies. "
                "The daily cost limit resets at local midnight.",
                is_reason=True,
            )
        if stop == "limit":
            raise Refused(
                "budget_exceeded",
                "Today's limit for background work has been reached.",
                is_reason=True,
            )
