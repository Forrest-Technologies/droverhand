"""Private plan operations using the same locks and limits as person-initiated edits."""

import copy
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from drover.agents import ToolCallRequest, ToolOutcome
from drover.awareness import items
from drover.data import TenantWork
from drover.ids import uuid7
from drover.memory.service import (
    MemoryPlans,
    _memory_limits,
    _text_length,
    flatten,
)
from drover.policy import Policy
from drover.redaction import redact
from drover.worker.ledger import Claim


def _entry(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if entry is None:
        return None
    return {k: entry.get(k) for k in ("id", "text", "due", "source", "source_ref", "updated_at")}


async def plan(
    work: TenantWork,
    claim: Claim,
    policy: Policy,
    request: ToolCallRequest,
    source: UUID,
    secrets: Sequence[str] = (),
) -> ToolOutcome:
    db = work.connection
    raw = await db.fetchval(
        """SELECT b.memory_settings FROM bots b JOIN threads t ON t.bot_id=b.id
        WHERE t.id=$1 AND b.id=$2 AND t.audience_user_id=$3 AND b.initiative_allowed
        AND NOT EXISTS(SELECT 1 FROM person_initiative i WHERE i.audience_user_id=$3
          AND (i.level='off' OR b.id=ANY(i.private_bot_ids))) FOR SHARE OF b""",
        claim.thread,
        claim.bot,
        claim.user,
    )
    if raw is None or not policy.enabled("AllowInitiative"):
        return ToolOutcome(
            {"error": "A game plan requires initiative in a private conversation."}, True
        )
    longest, allowed, _ = _memory_limits(
        raw,
        policy.limit("MaxMemoryNoteCharacters"),
        policy.limit("MaxMemoryCharactersPerPerson"),
    )
    await items.lock_plan(db, claim.user)
    current, _ = await items.read_plan(db, claim.user)
    content = {key: copy.copy((current or {}).get(key, [])) for key in items.LISTS}
    used = MemoryPlans._plan_used(content)
    limits: dict[str, Any] = {"characters_allowed": allowed, "longest_entry": longest}
    if request.tool_name == "plan_read":
        if any(entry.get("tainted") for entries in content.values() for entry in entries):
            await db.execute("UPDATE runs SET tainted=true WHERE id=$1", claim.run)
        return ToolOutcome(
            {
                **{k: [_entry(e) for e in values] for k, values in content.items()},
                **limits,
                "characters_used": used,
            }
        )
    args = request.arguments
    operation = args.get("operation")
    key = args.get("list")
    if (
        operation not in ("add", "change", "remove")
        or not isinstance(key, str)
        or key not in items.LISTS
    ):
        return ToolOutcome(
            {
                "error": "Set operation to add, change, or remove, and list to goals, upcoming, loops, or ideas."
            },
            True,
        )
    before = None
    if operation != "add":
        try:
            entry_id = UUID(str(args.get("entry_id")))
        except ValueError:
            return ToolOutcome({"error": "The argument entry_id is required."}, True)
        found = MemoryPlans._find_entry(content, entry_id)
        if not found:
            return ToolOutcome(
                {
                    "error": f"There is no plan entry with the id {entry_id}. plan_read shows the plan."
                },
                True,
            )
        old, index, before = found
        content[old].pop(index)
        used -= _text_length(str(before["text"]))
    now = datetime.now(UTC)
    entry = None
    if operation != "remove":
        value = args.get("text")
        text = flatten(redact(value, secrets)) if isinstance(value, str) else ""
        length = _text_length(text)
        shorter = before is not None and length <= _text_length(str(before["text"]))
        if not 0 < length <= longest or (not shorter and used + length > allowed):
            return ToolOutcome(
                {"error": "Write a nonempty plan entry within the game plan limits."}, True
            )
        due = before.get("due") if before else None
        if "due" in args:
            when = args["due"]
            try:
                if not isinstance(when, str):
                    raise TypeError
                parsed = datetime.fromisoformat(when) if when.strip() else None
                if parsed and not parsed.tzinfo:
                    raise ValueError
                due = parsed.astimezone(UTC).isoformat() if parsed else None
            except (TypeError, ValueError):
                return ToolOutcome(
                    {
                        "error": "The argument due is an ISO date and time, or an empty string to clear it."
                    },
                    True,
                )
        tainted = await db.fetchval("SELECT tainted FROM runs WHERE id=$1", claim.run)
        entry = {
            "id": before["id"] if before else str(uuid7()),
            "text": text,
            "due": due,
            "source": "conversation",
            "source_ref": str(source),
            "tainted": bool(tainted or (before and before.get("tainted"))),
            "updated_at": now.isoformat(),
            # Who noticed it stays, whichever bot writes it down again.
            "bot_id": (before and before.get("bot_id")) or str(claim.bot),
        }
        content[key].append(entry)
        used += length
    await items.save_plan(db, claim.space, claim.user, current, content, now)
    return ToolOutcome(
        {
            **limits,
            "operation": operation,
            "entry": _entry(entry),
            "before": _entry(before),
            "removed": _entry(before) if operation == "remove" else None,
            "characters_used": used,
        }
    )


async def crew(work: TenantWork, claim: Claim) -> ToolOutcome:
    bots = await work.connection.fetch(
        """SELECT b.id::text,b.name,b.handle,b.description_for_bots AS description,
        b.model,b.status,b.parent_bot_id::text AS parent_id FROM bot_ancestors a JOIN bots b ON b.id=a.descendant_bot_id
        WHERE a.ancestor_bot_id=$1 AND a.distance>0 AND b.status<>'removed' ORDER BY b.depth,b.name,b.id""",
        claim.bot,
    )
    return ToolOutcome({"bots": [dict(bot) for bot in bots]})
