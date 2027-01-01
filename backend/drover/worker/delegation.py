"""Persist the entire delegation edge before allowing the child to run."""

import json
from collections.abc import Sequence
from uuid import UUID

import asyncpg

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.governance import JsonValue
from drover.data import TenantWork
from drover.ids import uuid7
from drover.limits import Limits, _lower
from drover.policy import UNLIMITED, Policy
from drover.redaction import redact
from drover.runs.signals import USER_CHANNEL
from drover.threads.handoff import WAKE_CHATS
from drover.worker import bot_lookup
from drover.worker.ledger import Claim, append

NAMES = {"delegate", "message_bot", bot_lookup.NAME}
_TITLE_LENGTH = 500
MIXED_TREE_COST = (
    "This chain of tasks used models priced in more than one currency, "
    "so its cost cannot be checked against the limit."
)


def _over(detail: str, rest: str) -> dict[str, JsonValue]:
    return {
        "error": "This chain of tasks " + rest,
        "reason": "budget_exceeded",
        "detail": detail,
    }


async def tree_stats(work: TenantWork, parent: Claim, root: UUID) -> asyncpg.Record | None:
    # A run total has no currency. Check positive charges across all calls, even within
    # one run. Filtering out every run leaves a null sum for a mixed tree.
    return await work.connection.fetchrow(
        """SELECT count(*) AS total,count(*) FILTER(WHERE parent_run_id=$2) AS children,
                  sum(coalesce((usage->>'cost')::numeric,0)) FILTER(WHERE NOT mixed) AS cost
           FROM runs CROSS JOIN (
               SELECT count(DISTINCT upper(currency))>1 AS mixed FROM usage_records
               WHERE space_id=$3 AND root_run_id=$1 AND cost>0
           ) charges
           WHERE space_id=$3 AND root_run_id=$1""",
        root,
        parent.run,
        parent.space,
    )


async def begin(
    work: TenantWork,
    parent: Claim,
    policy: Policy,
    call: UUID,
    request: ToolCallRequest,
    secrets: Sequence[str] = (),
) -> Claim | ToolOutcome:
    """Starts the child run of a delegation, or says why not.

    The task the child is handed, and its conversation's title, pass the parent run's redactor
    (``secrets``, its own key or sign-in tokens) first (RunExecutor.Delegation).
    """
    db = work.connection
    run = await parent.lock(work)
    root = run["root_run_id"]
    message = request.tool_name == "message_bot"
    # Both reach any bot that accepts requests. A delegated task goes to a bot beneath this one.
    any_bot = message or request.tool_name == bot_lookup.NAME
    denied = ToolOutcome({"error": "Choose an active bot that accepts this task."}, True)
    if any_bot and not policy.enabled("AllowBotMessaging"):
        return denied
    task = request.arguments.get("question" if request.tool_name == bot_lookup.NAME else "task")
    try:
        bot = UUID(str(request.arguments.get("bot_id")))
    except ValueError:
        return denied
    if (
        not isinstance(task, str)
        or not task.strip()
        or len(task) > 100000
        or run["cancel_requested_at"]
    ):
        return denied
    target = await db.fetchrow(
        """SELECT b.*,s.settings,h.owner_user_id,caller.run_limits AS caller_limits
        FROM bots b JOIN spaces s ON b.space_id=s.id JOIN bots caller ON caller.id=$1
        JOIN threads h ON h.id=$2 WHERE b.id=$3 AND NOT b.is_chat_host AND b.accepts_bot_requests AND b.status='active'
        AND ($4 OR b.parent_bot_id=$1) FOR SHARE OF b""",
        parent.bot,
        parent.thread,
        bot,
        any_bot,
    )
    if not target:
        return denied
    if await db.fetchval(
        """WITH RECURSIVE path AS (SELECT id,bot_id,parent_run_id FROM runs WHERE id=$1
        UNION SELECT r.id,r.bot_id,r.parent_run_id FROM runs r JOIN path p ON r.id=p.parent_run_id)
        SELECT true FROM path WHERE bot_id=$2""",
        parent.run,
        bot,
    ):
        return ToolOutcome(
            {
                "error": f"{target['name']} is already working on this chain of tasks. "
                "Handing it this task would make a loop.",
                "reason": "loop_detected",
            },
            True,
        )
    stats = await tree_stats(work, parent, root)
    settings = json.loads(target["settings"])
    limits = Limits.resolve(policy, target["settings"], target["caller_limits"])
    if not stats:
        return ToolOutcome({"error": "This task has reached a delegation limit."}, True)
    # The tree's own budget is asked first, so a tree that is full says so. Each refusal names
    # its budget in `detail`, which a screen puts in its own words.
    depth = _lower(policy.values["MaxDelegationDepth"], settings.get("max_delegation_depth"))
    runs = _lower(
        policy.values["MaxRunsPerDelegationTree"], settings.get("max_runs_per_delegation_tree")
    )
    handoffs, cost = int(stats["children"]), stats["cost"]
    over: dict[str, JsonValue] | None = None
    if run["depth"] >= depth:
        over = _over("depth", f"is as deep as it may go: MaxDelegationDepth is {depth}.")
    elif stats["total"] >= runs:
        over = _over(
            "runs", f"has as many runs as it may have: MaxRunsPerDelegationTree is {runs}."
        )
    elif run["is_bot_request"] and (handoffs >= 1 or limits.delegations == 0):
        over = {
            "error": "This conversation allows no further requests. "
            "Reply now with what you know and any blocker.",
            "reason": "advice_limit",
        }
    elif handoffs >= limits.delegations:
        over = {
            "error": "This bot has handed work over as often as it may in one run: its limit "
            f"is {limits.delegations}. Finish with what has come back.",
            "reason": "budget_exceeded",
            "detail": "handoffs",
            "used": handoffs,
            "cap": limits.delegations,
        }
    elif limits.cents != UNLIMITED and cost is None:
        over = {"error": MIXED_TREE_COST, "reason": "budget_exceeded", "detail": "cost"}
    elif limits.cents != UNLIMITED and cost is not None and cost * 100 >= limits.cents:
        over = _over(
            "cost",
            f"has spent its budget: it cost {cost:.2f}, "
            f"and MaxDelegationTreeCostCents is {limits.cents}.",
        )
    if over is not None:
        return ToolOutcome(over, True)
    thread, child, source = uuid7(), uuid7(), uuid7()
    task = redact(task, secrets)
    await db.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,title)
        VALUES($1,$2,$3,$4,$5,'delegation',$6)""",
        thread,
        parent.space,
        parent.audience,
        bot,
        target["owner_user_id"],
        # ThreadService.Shorten: trimmed, at most 500 characters, none when blank.
        task.strip()[:_TITLE_LENGTH] or None,
    )
    await db.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,trigger_message_id,
        parent_run_id,root_run_id,parent_tool_call_id,depth,status,tainted,requires_call_approval,attempt,
        lease_owner,lease_expires_at,last_event_seq,started_at,is_bot_request)
        VALUES($1,$2,$3,$4,$5,'delegation',$6,$7,$8,$9,$10,'running',$11,$12,$13,$14,now()+interval '45 seconds',0,now(),$15)""",
        child,
        parent.space,
        thread,
        bot,
        parent.user,
        source,
        parent.run,
        root,
        call,
        run["depth"] + 1,
        run["requires_call_approval"] or (request.tool_name == bot_lookup.NAME and run["tainted"]),
        run["requires_call_approval"],
        parent.attempt,
        parent.owner,
        message,
    )
    await db.execute(
        """INSERT INTO messages(id,space_id,thread_id,audience_user_id,role,author_bot_id,run_id,position,parts)
        VALUES($1,$2,$3,$4,'user',$5,$6,1,$7)""",
        source,
        parent.space,
        thread,
        parent.audience,
        parent.bot,
        child,
        json.dumps([{"type": "text", "text": task}]),
    )
    await db.execute(
        """WITH started AS (UPDATE tool_calls SET child_run_id=$5,status='running',started_at=now()
           WHERE id=$4) """  # noqa: S608 - WAKE_CHATS is fixed SQL, all values are bound.
        + WAKE_CHATS,
        USER_CHANNEL,
        [parent.bot, bot] if request.tool_name != bot_lookup.NAME else [],
        parent.thread if request.tool_name != bot_lookup.NAME else None,
        call,
        child,
    )
    await append(
        work,
        parent,
        "delegation.started",
        {"toolCallId": call, "childRunId": child, "childBotId": bot, "childThreadId": thread},
    )
    return Claim(
        child,
        parent.space,
        parent.user,
        parent.owner,
        parent.attempt,
        thread,
        bot,
        parent.audience,
        root,
        parent.stream,
    )
