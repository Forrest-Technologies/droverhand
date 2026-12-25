"""Refresh a board by rerunning its stored reads through the current grants. No model is called."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.governance import JsonValue
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.pages.store import read_page, write_version
from drover.policy import Policy
from drover.websearch.tool import NAME as SEARCH
from drover.websearch.tool import configured as web_search_configured
from drover.websearch.tool import run as web_search
from drover.worker.conversations import conversation
from drover.worker.ledger import Claim
from drover.worker.tools import read_time
from drover.worker.web import fetch

_READS = frozenset({"time.now", "web.fetch", SEARCH, "conversation.search", "conversation.read"})


async def refresh_page(
    pool: DatabasePool, policy: Policy, space: UUID, user: UUID, page_id: UUID
) -> dict[str, Any]:
    scope = TenantScope(pool.raw_pool, TenantContext(space, user))
    async with scope.begin() as work:
        page = await read_page(work.connection, page_id)
        if page is None:
            raise Problem(404)
        if page["kind"] != "board":
            raise Problem(400, "Only a board can be refreshed.")
        reads = page["reads"] if isinstance(page["reads"], list) else []
        body = dict(page["body"]) if isinstance(page["body"], dict) else {}
        figures = [dict(item) for item in body.get("figures") or [] if isinstance(item, dict)]
        bot = page["botId"]
        thread = page["threadId"]
        audience = page["audience"]
        version = int(page["version"])
    notes: list[str] = []
    for item in reads:
        if not isinstance(item, dict) or not isinstance(item.get("tool"), str):
            continue
        tool = item["tool"]
        figure = item.get("figure") if isinstance(item.get("figure"), str) else None
        label = figure or tool
        allowed = await _allowed(pool, space, user, bot, tool)
        if not allowed:
            notes.append(f"{label} could not be refreshed.")
            continue
        if tool not in _READS:
            notes.append(f"{label} could not be refreshed.")
            continue
        outcome = await _run(pool, policy, space, user, bot, thread, audience, tool, item)
        value = _value(outcome)
        if outcome.is_error or value is None:
            notes.append(f"{label} could not be refreshed.")
            continue
        if figure:
            for row in figures:
                if row.get("label") == figure:
                    row["value"] = value
                    break
    body["figures"] = figures
    note = " ".join(notes)[:500] if notes else None
    async with scope.begin() as work:
        current = await read_page(work.connection, page_id)
        if current is None or int(current["version"]) != version:
            raise Problem(409, "This page changed while it was being refreshed.")
        await write_version(
            work.connection,
            space=space,
            page_id=page_id,
            audience=audience,
            body=body,
            reads=reads if isinstance(reads, list) else [],
            note=note,
        )
        found = await read_page(work.connection, page_id)
        await work.commit()
    if found is None:
        raise Problem(404)
    return found


async def _allowed(pool: DatabasePool, space: UUID, user: UUID, bot: UUID, tool: str) -> bool:
    scope = TenantScope(pool.raw_pool, TenantContext(space, user))
    async with scope.begin() as work:
        effect = await work.connection.fetchval(
            """SELECT g.effect FROM effective_grants($1) g
                 JOIN tools t ON t.id=g.tool_id
                WHERE t.name=$2 AND t.source_kind='builtin' AND t.state='available'""",
            bot,
            tool,
        )
    return bool(effect == "allow")


async def _run(
    pool: DatabasePool,
    policy: Policy,
    space: UUID,
    user: UUID,
    bot: UUID,
    thread: UUID,
    audience: UUID,
    tool: str,
    item: dict[str, Any],
) -> ToolOutcome:
    raw = item.get("arguments")
    arguments: dict[str, JsonValue] = (
        cast("dict[str, JsonValue]", raw) if isinstance(raw, dict) else {}
    )
    if tool == "time.now":
        return read_time(arguments.get("time_zone"))
    if tool == "web.fetch":
        return await fetch(arguments.get("url"), policy)
    if tool == SEARCH:
        search = web_search_configured()
        if search is None:
            return ToolOutcome({"error": "Search is not available."}, True)
        outcome, _ = await web_search(search, arguments, policy)
        return outcome
    scope = TenantScope(pool.raw_pool, TenantContext(space, user))
    async with scope.begin() as work:
        source = await work.connection.fetchval(
            """SELECT id FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                ORDER BY position DESC LIMIT 1""",
            thread,
        )
        if source is None:
            return ToolOutcome({"error": "This conversation has nothing to read."}, True)
        claim = Claim(
            run=thread,
            space=space,
            user=user,
            owner="refresh",
            attempt=0,
            thread=thread,
            bot=bot,
            audience=audience,
        )
        request = ToolCallRequest(
            run_id=str(thread),
            call_id="refresh",
            tool_id=tool,
            tool_name=tool.replace(".", "_"),
            arguments=arguments,
            approved=True,
        )
        return await conversation(work, claim, request, source)


def _value(outcome: ToolOutcome) -> str | None:
    result = outcome.result
    if isinstance(result, str) and result.strip():
        return result.strip()[:40]
    if not isinstance(result, dict):
        return None
    for key in ("value", "utc", "local", "text"):
        found = result.get(key)
        if isinstance(found, str) and found.strip():
            return found.strip()[:40]
    return None
