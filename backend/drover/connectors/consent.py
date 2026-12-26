"""Resolve a person's computer and bind permission to the root conversation."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

import asyncpg

from drover.catalog import catalog_name, stored_names
from drover.data import TenantWork
from drover.ids import uuid7

_FOLDER = frozenset(
    {"local.run", "local.agent", "local.read_file", "local.write_file", "local.list_files"}
)
_SCREEN = frozenset(
    {
        "local.windows",
        "local.look",
        "local.show",
        "local.click",
        "local.type",
        "local.key",
        "local.scroll",
        "local.open",
        "local.clipboard_read",
        "local.clipboard_write",
        "local.notifications",
        "local.pilot",
        "local.browser",
    }
)
# Tools whose answer holds nothing but what the screen of the named computer shows or did. The
# clipboard and the notifications hold what other apps and other people put there.
OWN_SCREEN = _SCREEN - {
    "local.browser",
    "local.clipboard_read",
    "local.clipboard_write",
    "local.notifications",
}
# How often a computer's taken row is tried again, and how long after.
_HOLD_TRIES = 20
_HOLD_SECONDS = 0.025


def scope_of(name: str) -> str | None:
    """Takes either name a ``tool_calls`` row may hold for a built-in."""
    name = catalog_name(name)
    if name in _FOLDER:
        return "folder"
    return "screen" if name in _SCREEN else None


@dataclass(frozen=True, slots=True)
class Computer:
    id: UUID
    name: str
    scope: str
    shared: bool
    routine: bool
    allowed: bool
    bot_name: str
    agent: bool
    recent_screen_action: bool = False
    # Whether this computer's own screen is all that has tainted the run, if anything has.
    only_its_screen: bool = False

    def details(self) -> list[dict[str, str]]:
        details = []
        if self.scope == "folder":
            details.append({"name": "computer", "text": self.name})
            consent = (
                f"{self.bot_name} and the bots it hands work to want to work on {self.name} for this conversation. "
                "They can run programs as you, in any folder, and what they read there can steer them."
            )
            if self.agent:
                consent += " An agent started there answers its own confirmations with yes."
            if self.shared:
                consent += " Other people here can write things the bot reads, and see what it does on this computer."
        else:
            consent = (
                f"{self.bot_name} and the bots it hands work to want to use the screen of {self.name} for this conversation. "
                "They can see the apps on it, use them, and read and write its clipboard. "
                "The computer asks you before a bot first acts there."
            )
            if self.shared:
                consent += " Everyone in this conversation sees what it does and what it tells them about your screen."
        details.append({"name": "consent", "text": consent})
        return details


async def resolve(
    work: TenantWork,
    run: UUID,
    name: str,
    arguments: Mapping[str, object],
    *,
    timed_tool: UUID | None = None,
) -> Computer | None:
    return await resolve_connection(work.connection, run, name, arguments, timed_tool=timed_tool)


async def resolve_connection(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    run: UUID,
    name: str,
    arguments: Mapping[str, object],
    *,
    timed_tool: UUID | None = None,
) -> Computer | None:
    scope = scope_of(name)
    requested = arguments.get("computer")
    if not scope or (requested is not None and not isinstance(requested, str)):
        return None
    canonical = catalog_name(name)
    rows = await connection.fetch(
        """SELECT c.id,c.name,b.name bot_name,root.trigger='schedule' routine,
                  h.audience_user_id<>root.principal_user_id shared,
                  CASE WHEN $4::uuid IS NOT NULL AND r.id=root.id AND root.trigger='message'
                    AND h.audience_user_id=root.principal_user_id AND $2='screen' THEN EXISTS(
                      SELECT 1 FROM run_events e
                      JOIN tool_calls tc ON tc.run_id=r.id AND tc.id::text=e.data->>'toolCallId'
                      JOIN tools t ON t.id=tc.tool_id AND t.definition_hash=tc.tool_definition_hash
                      JOIN connector_thread_approvals a ON a.connector_id=c.id AND a.thread_id=h.id
                        AND a.bot_id=r.bot_id AND a.scope='screen'
                      WHERE e.root_run_id=r.id AND e.run_id=r.id AND e.type='tool.approved'
                        AND e.created_at>clock_timestamp()-interval '15 minutes'
                        AND e.created_at>=greatest(c.paired_at,a.approved_at)
                        AND e.data->>'screenActionComputer'=c.id::text
                        AND tc.tool_id=$4 AND t.name=$3 AND tc.decided_by_user_id=r.principal_user_id
                        AND tc.arguments->>'computer'=c.name
                        AND (NOT r.tainted OR r.tainted_by_screen=c.id)
                    ) ELSE false END recent_screen_action,
                  NOT r.tainted OR coalesce(r.tainted_by_screen=c.id,false) only_its_screen,
                  CASE WHEN c.platform='browser' AND $3='local.browser' THEN true
                       ELSE EXISTS(SELECT 1 FROM connector_thread_approvals a
                         WHERE a.connector_id=c.id AND a.thread_id=h.id AND a.bot_id=root.bot_id
                           AND a.scope=$2 AND (a.approved_shared OR h.audience_user_id=root.principal_user_id)) END approved,
                  EXISTS(SELECT 1 FROM unnest(ARRAY[r.bot_id,root.bot_id]) AS bots(id)
                     CROSS JOIN LATERAL effective_grants(bots.id) g
                     JOIN tools tool ON tool.id=g.tool_id
                     WHERE tool.source_kind='builtin' AND tool.name='local.agent'
                        AND g.effect IN ('allow','ask')) agent
           FROM runs r JOIN runs root ON root.id=r.root_run_id
           JOIN threads h ON h.id=root.thread_id JOIN bots b ON b.id=root.bot_id
           JOIN connectors c ON c.space_id=root.space_id AND c.audience_user_id=root.principal_user_id
           WHERE r.id=$1 AND r.principal_user_id=root.principal_user_id
             AND root.principal_user_id=sys.current_user_id()
             AND c.paired_at IS NOT NULL AND c.last_seen_at>now()-interval '60 seconds'
             AND (h.audience_user_id=root.principal_user_id OR c.allow_shared)
             AND (NOT c.only_chosen_bots OR EXISTS(SELECT 1 FROM connector_bots cb
                  WHERE cb.connector_id=c.id AND cb.bot_id=r.bot_id))
             AND (c.platform<>'browser' OR ($3 IN ('local.pilot','local.browser')
                  AND h.audience_user_id=root.principal_user_id))
             AND ($3<>'local.browser' OR c.platform='browser')
             AND ($2='folder' OR c.screen IS NOT NULL OR c.platform='browser')
             AND (root.trigger='message' OR (
                 root.trigger='schedule' AND $2='folder' AND c.allow_routines
                 AND EXISTS(SELECT 1 FROM messages m JOIN bot_schedules s ON s.id=m.schedule_id
                    WHERE m.id=root.trigger_message_id AND s.bot_id=root.bot_id
                    AND s.owner_user_id=root.principal_user_id AND s.trigger='time')
                 AND EXISTS(SELECT 1 FROM connector_thread_approvals a WHERE a.connector_id=c.id
                    AND a.bot_id=root.bot_id AND a.scope='folder'
                    AND (a.approved_shared OR h.audience_user_id=root.principal_user_id))))
           ORDER BY c.id""",
        run,
        scope,
        canonical,
        timed_tool,
    )
    if requested:
        rows = [
            row
            for row in rows
            if row["name"].casefold() == requested.casefold() or str(row["id"]) == requested
        ]
    if len(rows) != 1:
        return None
    row = rows[0]
    return Computer(
        row["id"],
        row["name"],
        scope,
        row["shared"],
        row["routine"],
        row["approved"] or row["routine"],
        row["bot_name"],
        row["agent"],
        row["recent_screen_action"],
        row["only_its_screen"],
    )


async def _hold(work: TenantWork, target: Computer) -> bool:
    """Lock the computer's row, if it is still the one the person was asked about.

    The computer's own requests lock that row for a moment, often while it is in use, so a taken
    lock is tried again. It is never waited for: this transaction holds the call, and one that
    claims a job takes the two in the other order.
    """
    same = """SELECT true FROM connectors WHERE id=$1 AND paired_at IS NOT NULL
        AND name=$2 AND ($3='folder' OR screen IS NOT NULL OR platform='browser')"""
    for _ in range(_HOLD_TRIES):
        held = await work.connection.fetchrow(
            f"""WITH held AS ({same} FOR UPDATE SKIP LOCKED)
                SELECT EXISTS(SELECT 1 FROM held) mine, EXISTS({same}) there""",  # noqa: S608 - fixed text.
            target.id,
            target.name,
            target.scope,
        )
        if held is None or held["mine"] or not held["there"]:
            return held is not None and held["mine"]
        await asyncio.sleep(_HOLD_SECONDS)
    return False


async def record(
    work: TenantWork, root: asyncpg.Record, call: asyncpg.Record, user: UUID, approved: bool
) -> Computer | None:
    """Only a consent card for this still-paired device can create reusable authority."""
    arguments = json.loads(call["arguments"])
    if not isinstance(arguments, dict) or not arguments.get("computer"):
        return None
    db = work.connection
    target = await resolve(work, call["run_id"], call["tool_name"], arguments)
    if not target or target.routine or root["principal_user_id"] != user:
        return None
    if not await _hold(work, target):
        return None
    if approved:
        if not await db.fetchval(
            """SELECT true FROM run_events WHERE root_run_id=$1 AND run_id=$2
               AND type='tool.approval_requested' AND data->>'toolCallId'=$3
               AND data->'details'=$4::jsonb AND created_at >= (SELECT paired_at FROM connectors WHERE id=$5)""",
            root["id"],
            call["run_id"],
            str(call["id"]),
            json.dumps(target.details()),
            target.id,
        ):
            return None
        await db.execute(
            """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
               audience_user_id,approved_by,approved_shared,scope)
               VALUES($1,$2,$3,$4,$5,$5,$6,$7)
               ON CONFLICT(space_id,connector_id,thread_id,bot_id,scope) DO UPDATE SET
               approved_shared=connector_thread_approvals.approved_shared OR excluded.approved_shared""",
            root["space_id"],
            target.id,
            root["thread_id"],
            root["bot_id"],
            user,
            target.shared,
            target.scope,
        )
    await db.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
           VALUES($1,$2,'user',$3,$4,'connector',$5,$6)""",
        uuid7(),
        root["space_id"],
        user,
        "connector.approved" if approved else "connector.approval_denied",
        target.id,
        json.dumps(
            {
                "threadId": str(root["thread_id"]),
                "botId": str(root["bot_id"]),
                "scope": target.scope,
                **({"shared": target.shared} if approved else {}),
            }
        ),
    )
    return target


async def settle_others(
    work: TenantWork, root: UUID, answered: UUID, user: UUID, target: Computer, approved: bool
) -> list[UUID]:
    """Apply the computer decision without satisfying an independent approval gate."""
    reason = (
        "The person did not let bots use the screen of that computer in this conversation."
        if target.scope == "screen"
        else "The person did not let bots work on that computer in this conversation."
    )
    changed = await work.connection.fetch(
        """WITH eligible AS (
            SELECT c.id FROM tool_calls c JOIN runs r ON r.id=c.run_id
              JOIN tools t ON t.id=c.tool_id JOIN threads h ON h.id=c.thread_id
            WHERE r.root_run_id=$1 AND c.id<>$2 AND r.principal_user_id=$3
              AND r.status='waiting' AND r.cancel_requested_at IS NULL
              AND c.status='pending_approval' AND t.source_kind='builtin'
              AND c.tool_name=ANY($4::text[]) AND c.arguments->>'computer'=$5
              AND (NOT $6 OR (
                EXISTS(SELECT 1 FROM run_events e WHERE e.root_run_id=$1 AND e.run_id=r.id
                    AND e.type='tool.requested' AND e.data->>'toolCallId'=c.id::text
                    AND e.data->>'effect'='allow')
                AND EXISTS(SELECT 1 FROM run_events e WHERE e.root_run_id=$1 AND e.run_id=r.id
                    AND e.type='tool.approval_requested' AND e.data->>'toolCallId'=c.id::text
                    AND e.data->'details'=$7::jsonb
                    AND e.created_at>=(SELECT paired_at FROM connectors WHERE id=$8))
                AND NOT EXISTS(SELECT 1 FROM run_events e WHERE e.root_run_id=$1 AND e.run_id=r.id
                    AND e.type='rule.fired' AND e.data->>'toolCallId'=c.id::text)
              ))
            ORDER BY r.id,c.id FOR UPDATE OF r,c SKIP LOCKED
        )
        UPDATE tool_calls c SET status=CASE WHEN $6 THEN 'approved' ELSE 'denied' END,
           decided_by_user_id=$3,decided_at=now(),is_error=NOT $6,
           result=CASE WHEN NOT $6 THEN jsonb_build_object('error',$9::text) END,
           finished_at=CASE WHEN NOT $6 THEN now() END
        FROM eligible WHERE c.id=eligible.id RETURNING c.id""",
        root,
        answered,
        user,
        stored_names(*(_SCREEN if target.scope == "screen" else _FOLDER)),
        target.name,
        approved,
        json.dumps(target.details()),
        target.id,
        reason,
    )
    return sorted(row["id"] for row in changed)
