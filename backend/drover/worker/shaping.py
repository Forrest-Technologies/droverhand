"""What one execution's model calls are given: listed tools, fitting, and the run's activity for it.

Ported from RunExecutor.cs (tool split, added instructions, memory notice) and RunSession.cs (lookup
tool calls, which have no tool_calls row and need no grant).
"""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from drover.agents import ToolDefinition
from drover.agents.fitting import FitOptions
from drover.agents.governance import JsonValue
from drover.agents.history import _tool_call_id
from drover.agents.lookup import LOOKUP_NAMES, preferred, split
from drover.data import DatabasePool, TenantWork
from drover.ids import uuid7
from drover.redaction import redact_json
from drover.worker.feed import spoken
from drover.worker.ledger import Claim, append
from drover.worker.tools import Governor, preview

# RunOptions.cs and RunExecutor.cs.
DIRECT_TOOL_LIMIT = 30
LIKELY_TOOL_COUNT = 8
TOOL_FIND_LIMIT = 10
RECENT_TOOL_DAYS = 30
MAX_RECENT_TOOLS = 50
MAX_TOOL_QUERY_CHARACTERS = 1_000
KEEP_RECENT_MESSAGES = 6


async def unlisted_tools(
    work: TenantWork, claim: Claim, tools: Sequence[ToolDefinition], trigger: UUID | None
) -> frozenset[str]:
    """The tool servers' tools the model is not shown by name (ListedTools.Split).

    Only past the direct limit does this read anything: the tools the bot used lately and the
    words of the message that started the run pick which stay listed.
    """
    if len(tools) <= DIRECT_TOOL_LIMIT:
        return frozenset()
    db = work.connection
    recent = await db.fetch(
        """SELECT c.tool_id FROM tool_calls c JOIN runs r ON r.space_id=c.space_id AND r.id=c.run_id
           WHERE r.space_id=$1 AND r.bot_id=$2 AND c.space_id=$1
             AND r.started_at>=now()-make_interval(days=>$3)
           GROUP BY c.tool_id ORDER BY max(r.started_at) DESC,c.tool_id LIMIT $4""",
        claim.space,
        claim.bot,
        RECENT_TOOL_DAYS,
        MAX_RECENT_TOOLS,
    )
    parts = (
        await db.fetchval("SELECT parts FROM messages WHERE id=$1", trigger) if trigger else None
    )
    query = spoken(parts)[:MAX_TOOL_QUERY_CHARACTERS] if parts else None
    chosen = preferred(
        tools,
        DIRECT_TOOL_LIMIT,
        LIKELY_TOOL_COUNT,
        [str(row["tool_id"]) for row in recent],
        query,
    )
    listing = split(tools, DIRECT_TOOL_LIMIT, LIKELY_TOOL_COUNT, chosen)
    return frozenset(tool.name for tool in listing.lookup)


def fit_options(
    run: UUID,
    capabilities: object,
    model_settings: object,
    memory_settings: object,
) -> FitOptions:
    """The model's context and output sizes, and how many recent messages are never shortened."""
    caps = _mapping(capabilities)
    settings = _mapping(model_settings)
    memory = _mapping(memory_settings)
    return FitOptions(
        str(run),
        context_tokens=_positive(caps.get("contextSize")),
        output_tokens=_positive(settings.get("maxOutputTokens", settings.get("max_output_tokens")))
        or _positive(caps.get("maxOutputSize")),
        keep_recent=_positive(memory.get("keepRecentMessages", memory.get("keep_recent_messages")))
        or KEEP_RECENT_MESSAGES,
    )


def _mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, str):
        value = json.loads(value or "{}")
    return value if isinstance(value, Mapping) else {}


def _positive(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def result_loader(
    pool: DatabasePool, claim: Claim
) -> Callable[[str], Awaitable[tuple[bool, JsonValue]]]:
    """tool_result_read's store: a finished call of this run, by the id the model knows it by
    (ToolResultReader reads any row with a result; an error is a result too)."""

    async def load(call: str) -> tuple[bool, JsonValue]:
        if not 0 < len(call) <= 200:
            return False, None
        async with claim.begin(pool) as work:
            row = await work.connection.fetchrow(
                """SELECT result FROM tool_calls WHERE run_id=$1 AND model_call_id=$2
                   AND status IN ('completed','failed')""",
                claim.run,
                call,
            )
        if row is None or row["result"] is None:
            return False, None
        value: JsonValue = json.loads(row["result"])
        return True, value

    return load


# ------------------------------------------------------------------------- instructions applied


@dataclass(frozen=True, slots=True)
class Applied:
    blocks: tuple[str, ...]
    style: str | None

    @property
    def data(self) -> dict[str, object]:
        return {"blocks": list(self.blocks), "style": self.style}


def applied(names: Sequence[str], own_style: str | None, space_style: str | None) -> Applied | None:
    """Which blocks and whose style this execution was given, by name only (AddedInstructions)."""
    style = "person" if own_style else "space" if space_style else None
    if not names and style is None:
        return None
    return Applied(tuple(names), style)


async def record_applied(work: TenantWork, claim: Claim, given: Applied | None) -> None:
    """instructions.applied, when it differs from what the run last recorded (RecordAddedInstructions)."""
    if given is None:
        return
    last = await work.connection.fetchval(
        """SELECT data FROM run_events WHERE run_id=$1 AND type='instructions.applied'
           ORDER BY seq DESC LIMIT 1""",
        claim.run,
    )
    if last is not None:
        recorded = json.loads(last) if isinstance(last, str) else last
        if (
            isinstance(recorded, dict)
            and recorded.get("style") == given.style
            and recorded.get("blocks") == list(given.blocks)
        ):
            return
    await append(work, claim, "instructions.applied", given.data)


# --------------------------------------------------------------------------- memory unavailable


async def note_memory_unavailable(
    work: TenantWork, claim: Claim, provider: str, reason: str
) -> None:
    """memory_service_unavailable, once per run (RunExecutor.RecallServiceMemory)."""
    noted = await work.connection.fetchval(
        "SELECT true FROM run_events WHERE run_id=$1 AND type='memory_service_unavailable' LIMIT 1",
        claim.run,
    )
    if not noted:
        await append(
            work, claim, "memory_service_unavailable", {"provider": provider, "reason": reason}
        )


# ---------------------------------------------------------------------------- lookup tool calls


class LookupCalls:
    """Records the calls no governor sees: tools_find, tools_use and tool_result_read, and a call
    to a name no run tool has (the framework answers it as not found).

    They have no tool_calls row. Their tool.requested is noted as the model asks for them
    (CallRecorder: "allow" for a lookup tool, "deny" for any other name, as RunSession.Effect
    says), so it is written in order with the run's other calls. When the result arrives, the
    call and its result are kept as messages like any other tool's, and tool.completed is
    written, in one transaction. The run's secrets are removed from the kept call (the
    history's WithRedactedArguments) and from the preview (RunSession.Preview).
    """

    def __init__(
        self,
        pool: DatabasePool,
        claim: Claim,
        governor: Governor,
        governed: frozenset[str],
        secrets: Sequence[str] = (),
    ) -> None:
        self.pool = pool
        self.claim = claim
        self.governor = governor
        # The names the gate decides: their calls are the governor's to record.
        self.governed = governed
        self.secrets = secrets
        self.pending: dict[str, tuple[str, str]] = {}

    def requested(self, call_id: str, name: str, arguments: str) -> bool:
        if name in self.governed and name not in LOOKUP_NAMES:
            return False
        self.pending[call_id] = (name, arguments)
        return True

    async def finished(self, call_id: str, is_error: bool, result: str) -> bool:
        found = self.pending.pop(call_id, None)
        if found is None:
            return False
        name, arguments = found
        c = self.claim
        tool_call = _tool_call_id(c.run, call_id)
        value: JsonValue = json.loads(result)
        redacted = redact_json(json.loads(arguments), self.secrets)
        # Requested already, unless the model's stream never showed the call (asked is once).
        self.governor.asked(call_id, name, cast("Mapping[str, JsonValue]", redacted))
        # RunSession.CompleteTool: once a call.
        completed = call_id not in c.calls.completed
        c.calls.completed.add(call_id)
        async with c.begin(self.pool) as work:
            await c.lock(work)
            for role, part in (
                (
                    "assistant",
                    {
                        "type": "tool_call",
                        "tool_call_id": str(tool_call),
                        "call_id": call_id,
                        "tool_name": name,
                        "arguments": redacted,
                    },
                ),
                (
                    "tool",
                    {
                        "type": "tool_result",
                        "tool_call_id": str(tool_call),
                        "call_id": call_id,
                        "is_error": is_error,
                        "result": value,
                    },
                ),
            ):
                await _message(work, c, role, part)
            if completed:
                await append(
                    work,
                    c,
                    "tool.completed",
                    {
                        "toolCallId": tool_call,
                        "outcome": "failed" if is_error else "completed",
                        "isError": is_error,
                        "preview": preview(value, self.secrets, name),
                        "durationMs": 0,
                    },
                )
            await work.commit()
        return True


async def _message(work: TenantWork, c: Claim, role: str, part: dict[str, object]) -> None:
    await work.connection.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,run_id,parts,parent_id)
        SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,$5,$6,$7,$8,last.id FROM (SELECT 1) seed
        LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$4 AND position IS NOT NULL
            AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) last ON true""",
        uuid7(),
        c.space,
        c.audience,
        c.thread,
        role,
        c.bot,
        c.run,
        json.dumps([part]),
    )
