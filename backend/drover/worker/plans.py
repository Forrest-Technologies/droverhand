"""Private plan operations using the same locks and limits as person-initiated edits."""

import copy
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final, cast
from uuid import UUID

from drover.agents import ToolCallRequest, ToolOutcome
from drover.awareness import checks, evidence, items
from drover.awareness.evidence import Evidence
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
from drover.schedules.initiative import zone_of
from drover.worker.ledger import Claim

_NAME_CHARACTERS: Final = 120
_REASON_CHARACTERS: Final = 160
_MATTERS: Final = ("upcoming", "loops")
_NO_SUCH_EVIDENCE: Final = (
    "Nothing was found for that evidence. Pass the ref of a message in this person's conversations, "
    "or the id of an item a read tool returned."
)
_EVIDENCE_REQUIRED: Final = (
    "Pass evidence: the ref of the message, or the id of the item, that shows it."
)
_NOT_NEWS: Final = (
    "That is where this entry came from. Pass what shows that it was done, or leave the entry open."
)
_CLOSED_BEFORE: Final = "Something from this source was already closed or dismissed. Leave it unless there is newer evidence."
_SAME_SOURCE: Final = (
    "This entry came from the same source, so nothing was added. Change it if there is more to say. "
    "If yours is a different matter, add it again with separate set to true."
)
_NOT_A_MOMENT: Final = (
    "The argument when is an ISO date with or without a time, or a day such as tomorrow or friday, "
    "with or without a time such as 09:00."
)
_NOT_A_DATE: Final = (
    "The argument due is an ISO date with or without a time, a day such as today, tomorrow or friday "
    "with or without a time such as 15:00, or an empty string to clear it. A day needs evidence "
    "whose date is known."
)


def _entry(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if entry is None:
        return None
    names = ("id", "text", "due", "source", "source_ref", "updated_at")
    owed = {"owed_by": entry["owed_by"]} if entry.get("owed_by") else {}
    return {name: entry.get(name) for name in names} | owed


def _needs_evidence(operation: str, before: str, after: str, args: Mapping[str, Any]) -> bool:
    """What a planning pass may not do on its own word: open a matter, move when it is due, or say
    that a promise was kept."""
    if operation == "add":
        return True
    if operation == "remove" or after not in _MATTERS:
        return before == "loops"
    return "due" in args


async def _made_before(
    db: items.Connection,
    claim: Claim,
    shown: Evidence,
    args: Mapping[str, Any],
    content: dict[str, list[dict[str, Any]]],
    now: datetime,
) -> ToolOutcome | None:
    """What a second entry from one source comes to. An open one is the same matter unless the model
    says otherwise, and a closed one stays closed until there is something newer."""
    for row in await items.made_of(db, claim.user, shown.ref):
        known = json.loads(row["evidence"])
        news = shown.adds_to(known)
        if row["state"] not in ("open", "waiting"):
            if not news:
                return ToolOutcome({"error": _CLOSED_BEFORE}, True)
            continue
        found = MemoryPlans._find_entry(cast("dict[str, object]", content), row["id"])
        if found is None or args.get("separate") is True:
            continue
        if news:
            await items.add_evidence(db, claim.user, row["id"], evidence.joined(known, shown), now)
        return ToolOutcome({"operation": "add", "existing": _entry(found[2]), "note": _SAME_SOURCE})
    return None


async def _look_again(
    db: items.Connection,
    claim: Claim,
    policy: Policy,
    args: Mapping[str, Any],
    secrets: Sequence[str],
) -> ToolOutcome:
    now = datetime.now(UTC)
    reason = args.get("reason")
    why = flatten(redact(reason, secrets))[:_REASON_CHARACTERS] if isinstance(reason, str) else ""
    if not why:
        return ToolOutcome({"error": "Say in reason what to look for then."}, True)
    try:
        entry = UUID(str(args.get("entry_id")))
    except ValueError:
        return ToolOutcome({"error": "The argument entry_id is required."}, True)
    zone = zone_of(
        await db.fetchval(
            "SELECT quiet_hours->>'time_zone' FROM person_initiative WHERE audience_user_id=$1",
            claim.user,
        )
    )
    try:
        at = evidence.due_at(str(args.get("when") or ""), now, zone)
    except (ValueError, OverflowError):
        at = None
    if at is None:
        return ToolOutcome({"error": _NOT_A_MOMENT}, True)
    when, problem = await checks.ask(db, policy, claim.user, claim.run, entry, at, why, now)
    if when is None:
        return ToolOutcome({"error": problem}, True)
    return ToolOutcome({"entry_id": str(entry), "look_again_at": when.astimezone(zone).isoformat()})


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
    if request.tool_name == "plan_look_again":
        return await _look_again(db, claim, policy, request.arguments, secrets)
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
    old = key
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
    if operation == "remove":
        key = old
    now = datetime.now(UTC)
    run = await db.fetchrow(
        """SELECT r.tainted,r.trigger='initiative' AS thinking_ahead,r.trigger_message_id,
             coalesce(i.quiet_hours->>'time_zone','UTC') AS zone
           FROM runs r LEFT JOIN person_initiative i ON i.audience_user_id=$2 WHERE r.id=$1""",
        claim.run,
        claim.user,
    )
    if run is None:
        raise RuntimeError(f"Run {claim.run} is not there.")
    # Goals and ideas are thoughts. What is coming up or still open is something somebody said.
    matter = key in _MATTERS or old in _MATTERS
    shown: Evidence | None = None
    if matter and args.get("evidence"):
        shown = await evidence.find(db, claim.user, claim.run, args["evidence"])
        if shown is None:
            return ToolOutcome({"error": _NO_SUCH_EVIDENCE}, True)
    elif matter and not run["thinking_ahead"]:
        # In a conversation, what the person just wrote.
        shown = await evidence.find(
            db, claim.user, claim.run, str(run["trigger_message_id"])
        ) or Evidence(evidence.CONVERSATION, str(source), now, tainted=bool(run["tainted"]))
    known = cast("list[dict[str, Any]]", before.get("evidence") or []) if before else []
    if (
        matter
        and run["thinking_ahead"]
        and shown is None
        and _needs_evidence(str(operation), old, key, args)
    ):
        return ToolOutcome({"error": _EVIDENCE_REQUIRED}, True)
    entry = None
    # What the person just wrote may hold several matters, and nobody else has seen it yet.
    if operation == "add" and shown is not None and args.get("evidence"):
        refused = await _made_before(db, claim, shown, args, content, now)
        if refused is not None:
            return refused
    if operation == "remove" and before is not None:
        if key == "loops" and run["thinking_ahead"] and shown and not shown.adds_to(known):
            return ToolOutcome({"error": _NOT_NEWS}, True)
        if shown is not None:
            await items.add_evidence(db, claim.user, entry_id, evidence.joined(known, shown))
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
                at = evidence.due_at(when, shown.at if shown else now, zone_of(run["zone"]))
                due = at.isoformat() if at else None
            except (TypeError, ValueError, OverflowError):
                return ToolOutcome({"error": _NOT_A_DATE}, True)
        owed_by = args.get("owed_by", before.get("owed_by") if before else None)
        entry = {
            "id": before["id"] if before else str(uuid7()),
            "text": text,
            "due": due,
            "source": shown.source if shown else "conversation",
            "source_ref": shown.ref if shown else str(source),
            "tainted": bool(
                run["tainted"] or (shown and shown.tainted) or (before and before.get("tainted"))
            ),
            "updated_at": now.isoformat(),
            # Who noticed it stays, whichever bot writes it down again.
            "bot_id": (before and before.get("bot_id")) or str(claim.bot),
        }
        if key in _MATTERS:
            entry["evidence"] = evidence.joined(known, shown) if shown else known
            entry["owed_by"] = (
                flatten(redact(owed_by, secrets))[:_NAME_CHARACTERS] or None
                if key == "loops" and isinstance(owed_by, str)
                else None
            )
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
