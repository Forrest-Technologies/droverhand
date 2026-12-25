"""Agent note operations run in the same fenced transaction as the tool result."""

import json
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

import asyncpg

from drover.agents import ToolCallRequest, ToolOutcome
from drover.catalog import stored_names
from drover.data import TenantWork
from drover.ids import uuid7
from drover.memory.service import (
    _NOTE_LOCK_SEED,
    MemoryPlans,
    _memory_limits,
    _text_length,
    flatten,
)
from drover.policy import Policy
from drover.redaction import redact
from drover.rules.runtime import RuleRuntime
from drover.rules.types import RuleEnforcementError
from drover.worker.ledger import Claim

NAMES = frozenset({"memory.list", "memory.save", "memory.change", "memory.forget"})
WRITES = NAMES - {"memory.list"}
MODEL_NAMES = frozenset(name.replace(".", "_") for name in NAMES)

_SETTINGS = """SELECT b.memory_settings,t.audience_user_id=$3 AS private,
    CASE WHEN b.is_chat_host THEN EXISTS(SELECT FROM runs WHERE thread_id=$1 AND tainted)
         ELSE (SELECT tainted FROM runs WHERE id=$4) END AS tainted
    FROM bots b JOIN threads t ON t.bot_id=b.id WHERE t.id=$1 AND b.id=$2"""


def handles(notes: Iterable[UUID]) -> dict[UUID, str]:
    """What the bot calls each note: the last eight digits of its ID, which are random, or the whole
    ID when two notes share them. A whole ID costs a model more than most notes do."""
    ids = list(notes)
    shared = Counter(note.hex[-8:] for note in ids)
    return {note: note.hex[-8:] if shared[note.hex[-8:]] == 1 else str(note) for note in ids}


def _named(rows: list[asyncpg.Record], given: object) -> asyncpg.Record | None:
    wanted = given.strip().strip("[]").lower() if isinstance(given, str) else ""
    names = handles(row["id"] for row in rows)
    return next((r for r in rows if wanted in (names[r["id"]], str(r["id"]), r["id"].hex)), None)


def _refused(reason: str) -> ToolOutcome:
    return ToolOutcome({"error": reason}, True)


async def shared_rows(work: TenantWork, user: UUID) -> list[asyncpg.Record]:
    return await work.connection.fetch(
        "SELECT * FROM memories WHERE audience_user_id=$1 AND bot_id IS NULL ORDER BY created_at,id",
        user,
    )


def _version(row: asyncpg.Record) -> str:
    return f"{row['id']}:{row['updated_at'].isoformat()}"


async def approval_note(
    work: TenantWork, claim: Claim, call: UUID, name: str, arguments: str, secrets: Sequence[str]
) -> dict[str, str]:
    args = json.loads(arguments)
    raw = args.get("text")
    shown = {"text": flatten(redact(raw, secrets)) if isinstance(raw, str) else ""}
    if name != "memory.save":
        old = _named(await shared_rows(work, claim.user), args.get("note_id"))
        if old:
            shown["before"] = redact(old["text"], secrets)
        await work.connection.execute(
            "UPDATE tool_calls SET chat_note=$2 WHERE id=$1",
            call,
            json.dumps({"expected": _version(old) if old else None}),
        )
    return shown


async def approve_other_notes(
    work: TenantWork,
    policy: Policy,
    run: UUID,
    space: UUID,
    user: UUID,
    chosen: UUID,
) -> list[UUID]:
    db = work.connection
    pending = await db.fetch(
        """SELECT c.id,t.name,c.arguments FROM tool_calls c JOIN tools t ON t.id=c.tool_id
           WHERE t.source_kind='builtin' AND c.run_id=$1 AND c.audience_user_id=$2 AND c.id<>$3
             AND c.status='pending_approval' AND t.name=ANY($4::text[])
             AND c.tool_name=ANY($5::text[]) AND NOT EXISTS (
               SELECT FROM run_events e WHERE e.run_id=$1 AND e.type='rule.fired'
               AND e.data->>'toolCallId'=c.id::text AND e.data->>'effect'='ask')
           FOR UPDATE OF c""",
        run,
        user,
        chosen,
        sorted(WRITES),
        stored_names(*sorted(WRITES)),
    )
    if not pending:
        return []
    # An administrator may have introduced a rule since the cards appeared.
    rules = await RuleRuntime(policy).load(work, space)
    approved: list[UUID] = []
    if any(
        r.enabled and not r.off_here and r.checkpoint == "before_tool" and r.effect == "ask"
        for r in rules.rules
    ):
        counts = await db.fetchrow(
            """SELECT (SELECT count(*) FROM tool_calls WHERE run_id=$1) calls,
            coalesce((usage->>'input_tokens')::bigint,0)+coalesce((usage->>'output_tokens')::bigint,0) tokens
            FROM runs WHERE id=$1""",
            run,
        )
        if not counts:
            return []
        for call in pending:
            try:
                check = await rules.before_tool(
                    call["name"],
                    "write",
                    json.loads(call["arguments"]),
                    tool_calls=counts["calls"],
                    tokens=counts["tokens"],
                )
            except RuleEnforcementError:
                continue
            if not check or check.effect != "ask":
                approved.append(call["id"])
    else:
        approved = [c["id"] for c in pending]
    if approved:
        await db.execute(
            """UPDATE tool_calls SET status='approved',decided_by_user_id=$2,decided_at=now(),
            chat_note=coalesce(chat_note,'{}'::jsonb)||'{"batch":true}'::jsonb
            WHERE id=ANY($1::uuid[])""",
            approved,
            user,
        )
    return approved


async def _receipt(
    work: TenantWork,
    call: UUID,
    note: UUID,
    changed: object,
    old: asyncpg.Record | None,
) -> None:
    before = None
    if old:
        before = {
            k: old[k]
            for k in (
                "text",
                "tainted",
                "source_thread_id",
                "source_message_id",
                "written_by_bot_id",
                "created_at",
            )
        }
    await work.connection.execute(
        "UPDATE tool_calls SET chat_note=$2 WHERE id=$1",
        call,
        json.dumps({"id": str(note), "changed": changed, "before": before}, default=str),
    )


async def notes(
    work: TenantWork,
    claim: Claim,
    policy: Policy,
    request: ToolCallRequest,
    source: UUID,
    secrets: Sequence[str] = (),
    call: asyncpg.Record | None = None,
) -> ToolOutcome:
    db = work.connection
    shared = claim.bot == claim.space
    lists = request.tool_name == "memory_list"
    bot = await db.fetchrow(
        _SETTINGS if lists else _SETTINGS + " FOR SHARE OF b",
        claim.thread,
        claim.bot,
        claim.user,
        claim.run,
    )
    limit, total, enabled = _memory_limits(
        bot["memory_settings"] if bot else "{}",
        policy.limit("MaxMemoryNoteCharacters"),
        policy.limit("MaxMemoryCharactersPerPerson"),
    )
    if shared:
        total = policy.limit("MaxSharedMemoryCharactersPerPerson")
        limit = policy.limit("MaxMemoryNoteCharacters")
    if not bot or not enabled:
        return _refused("Memory is off for this bot, so it keeps no notes.")
    if not bot["private"]:
        return _refused(
            "Notes are kept only in a conversation private to the person they are about."
        )
    if not lists:
        await MemoryPlans._lock(db, claim.bot, claim.user, _NOTE_LOCK_SEED)
    rows = (
        await shared_rows(work, claim.user)
        if shared
        else await MemoryPlans._notes(db, claim.bot, claim.user)
    )
    used = sum(_text_length(r["text"]) for r in rows)
    if lists:
        names = handles(r["id"] for r in rows)
        return ToolOutcome(
            {
                "notes": [
                    {
                        "id": names[r["id"]],
                        "text": r["text"],
                        "written_by": "bot" if r["written_by_bot_id"] else "person",
                        "changed": r["updated_at"].date().isoformat(),
                    }
                    for r in rows
                ],
                "characters_used": used,
                "characters_allowed": total,
                "longest_note": limit,
            }
        )
    old = None
    if request.tool_name != "memory_save":
        given = request.arguments.get("note_id")
        old = _named(rows, given)
        if not old:
            return _refused(
                f"There is no note with the ID {str(given)[:40]!r} among your notes about this "
                "person. memory_list shows them."
            )
        if shared and call and call["approval_request_id"]:
            preview = json.loads(call["chat_note"] or "{}")
            if preview.get("expected") != _version(old):
                return _refused(
                    "This note has changed since. Read it again before suggesting a change."
                )
        if request.tool_name == "memory_forget":
            await db.execute("DELETE FROM memories WHERE id=$1", old["id"])
            name = handles(row["id"] for row in rows)[old["id"]]
            removed: dict[str, Any] = {"removed": name, "text": old["text"]}
            if shared and call:
                await _receipt(work, call["id"], old["id"], None, old)
                removed["aboutYou"] = {"action": "remove", "text": old["text"]}
            return ToolOutcome(removed)
    raw = request.arguments.get("text")
    text = flatten(redact(raw, secrets)) if isinstance(raw, str) else ""
    length = _text_length(text)
    if not text:
        return _refused("The argument text is required: the note, in a sentence or two.")
    if length > limit:
        return _refused(
            f"This note is {length} characters long, and a note may hold at most {limit}. "
            "Keep one fact to a note, in fewer words. Merge related notes or remove one."
        )
    # Saving what a note already says would only fill the allowance.
    same = None if old else next((r for r in rows if r["text"] == text), None)
    replaced = _text_length(old["text"]) if old else 0
    # A note that gets shorter is always taken: it is how a bot over a lowered limit makes room.
    if not same and length > replaced and used - replaced + length > total:
        return _refused(
            f"Your notes about this person hold {used} of the {total} characters they may hold, "
            f"and this one needs {length - replaced} more. Nothing was saved. Merge related notes "
            "with memory_change, or remove one that no longer holds with memory_forget."
        )
    if old:
        note = old["id"]
        changed = await db.fetchval(
            """UPDATE memories SET text=$2,written_by_user_id=NULL,written_by_bot_id=$3,
            source_thread_id=$4,source_message_id=$5,updated_at=clock_timestamp(),tainted=tainted OR $6
            WHERE id=$1 RETURNING updated_at""",
            note,
            text,
            claim.bot,
            claim.thread,
            source,
            bot["tainted"],
        )
    elif same:
        note, length = same["id"], 0
    else:
        note = uuid7()
        changed = await db.fetchval(
            """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,written_by_bot_id,
            source_thread_id,source_message_id,tainted) VALUES($1,$2,$3,nullif($4::uuid,$2::uuid),$5,$4,$6,$7,$8)
            RETURNING updated_at""",
            note,
            claim.space,
            claim.user,
            claim.bot,
            text,
            claim.thread,
            source,
            bot["tainted"],
        )
    # The call's own arguments stay in the conversation, so the text is said again only when what is
    # kept is not what was sent.
    result: dict[str, Any] = {"note_id": handles({note, *(r["id"] for r in rows)})[note]}
    if shared and call and not same:
        await _receipt(work, call["id"], note, changed, old)
        result["aboutYou"] = {"action": "change" if old else "save", "text": text}
    if text != raw:
        result["text"] = text
    if old:
        result["before"] = old["text"]
    return ToolOutcome(
        {**result, "characters_used": used - replaced + length, "characters_allowed": total}
    )
