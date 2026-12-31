"""Crew mutations performed inside the worker's fenced tenant transaction."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import asyncpg

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.bots.service import Access, BotProblem, Bots
from drover.catalog import builtins
from drover.data import DatabasePool, TenantWork
from drover.ids import uuid7
from drover.mcp.names import names as mcp_names
from drover.policy import Policy
from drover.sandboxes import retire_live_for_owners
from drover.worker.ledger import Claim

_CREW = {"crew.list", "crew.add", "crew.change", "crew.remove"}
_EFFECT = {"deny": 0, "ask": 1, "allow": 2}
_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "web": ("web.",),
    "web tools": ("web.",),
    "web search": ("web.search",),
    "search": ("web.search",),
    "web fetch": ("web.fetch",),
    "fetch": ("web.fetch",),
    "sandbox": ("sandbox.",),
    "shell": ("sandbox.",),
    "terminal": ("sandbox.",),
    "computer": ("computer.",),
    "computer use": ("computer.",),
    "desktop": ("computer.",),
    "image": ("image.create",),
    "image generation": ("image.create",),
    "memory": ("memory.",),
    "notes": ("memory.",),
    "routines": ("routine.",),
    "rules": ("rule.",),
    "delegate": ("delegate",),
    "time": ("time.now",),
}


@dataclass(frozen=True, slots=True)
class _Model:
    connection_id: UUID
    connection_name: str
    model: str
    display_name: str


async def crew_change(
    work: TenantWork,
    pool: DatabasePool,
    claim: Claim,
    policy: Policy,
    name: str,
    args: dict[str, object],
) -> ToolOutcome:
    """Apply one crew mutation without opening another tenant scope."""
    service = Bots(pool, policy)
    try:
        caller = await _authorize(work, claim, policy)
        await service._lock_tree(work.connection, claim.space)
        if name == "crew.add":
            result = await _add(work, service, claim, policy, caller, args)
            return ToolOutcome(cast("JsonValue", result))
        target = await _target(work, claim.bot, _uuid(args, "bot_id"))
        if name == "crew.change":
            result = await _change(work, service, claim, policy, caller, target, args)
            return ToolOutcome(cast("JsonValue", result))
        if name == "crew.remove":
            result = await _remove(work, service, claim, target, args)
            return ToolOutcome(cast("JsonValue", result))
        return ToolOutcome({"error": "This crew operation is not available."}, True)
    except (BotProblem, ValueError) as failure:
        return ToolOutcome({"error": str(failure)}, True)


async def crew_requires_approval(
    work: TenantWork,
    claim: Claim,
    policy: Policy,
    args: dict[str, object],
) -> bool:
    """Return whether valid requested grants make crew.change ask once."""
    try:
        requested = _tools(args)
        if not requested or not policy.enabled("AllowBotsBuildingBots"):
            return False
        target = await _target(work, claim.bot, _uuid(args, "bot_id"))
        parent = await work.connection.fetchrow(
            "SELECT * FROM bots WHERE id=$1 AND status<>'removed'", target["parent_bot_id"]
        )
        if parent is None:
            return False
        grants = await _resolve_tools(work, claim.bot, parent["id"], requested, policy)
        metadata = {item.name: item for item in builtins(boards=True)}
        for tool, effect in grants:
            item = metadata.get(tool["name"])
            if effect == "ask" or (item is not None and item.alwaysAsks):
                return True
            tool_name = cast(str, tool["name"])
            if tool_name.startswith(("computer.", "sandbox.", "local.")):
                return True
            if tool["tool_connection_id"] is not None and not _trusted_read(tool):
                return True
        return False
    except (BotProblem, ValueError):
        return False


async def _authorize(work: TenantWork, claim: Claim, policy: Policy) -> asyncpg.Record:
    if not policy.enabled("AllowBotsBuildingBots"):
        raise BotProblem("This server does not let bots make or manage bots.")
    row = await work.connection.fetchrow(
        """SELECT b.*,m.role FROM bots b
             JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$2
            WHERE b.id=$1 AND b.status='active' FOR UPDATE OF b""",
        claim.bot,
        claim.user,
    )
    if row is None:
        raise BotProblem("This bot is paused or removed, so it cannot manage bots.")
    if row["role"] not in {"owner", "admin"}:
        raise BotProblem(
            "Only an owner or admin of this space can make or change bots for this run."
        )
    return row


async def _target(work: TenantWork, caller: UUID, target: UUID) -> asyncpg.Record:
    if target == caller:
        raise BotProblem(
            "A bot cannot change itself with the crew tools, only the bots beneath it."
        )
    row = await work.connection.fetchrow(
        """SELECT b.* FROM bot_ancestors path
             JOIN bots b ON b.id=path.descendant_bot_id
            WHERE path.ancestor_bot_id=$1 AND path.descendant_bot_id=$2
              AND path.distance>0 AND b.status<>'removed' FOR UPDATE OF b""",
        caller,
        target,
    )
    if row is None:
        raise BotProblem(
            f"There is no bot with the id {target} beneath this bot. crew_list shows them."
        )
    return row


async def _add(
    work: TenantWork,
    service: Bots,
    claim: Claim,
    policy: Policy,
    caller: asyncpg.Record,
    args: dict[str, object],
) -> dict[str, object]:
    name = _required_text(args, "name")
    description = _required_text(args, "description", allow_empty=True)
    instructions = _required_text(args, "instructions", allow_empty=True)
    service._validate_text(name, description, instructions)
    parent_id = _optional_uuid(args, "parent_id") or claim.bot
    parent = caller if parent_id == claim.bot else await _target(work, claim.bot, parent_id)
    settings = _object(
        await work.connection.fetchval("SELECT settings FROM spaces WHERE id=$1", claim.space)
    )
    await service._require_bot_room(work.connection, claim.space)
    await service._check_tree_room(work.connection, parent, settings)
    model = await _resolve_model(work, caller, args, settings, adding=True)
    requested = _tools(args)
    grants = await _resolve_tools(work, claim.bot, parent["id"], requested, policy)
    needs_sandbox, needs_desktop = _sandbox_needs(grants)
    if needs_desktop and not policy.enabled("AllowDesktopSandboxes"):
        raise BotProblem("This server does not offer sandboxes with a screen.")
    identifier = uuid7()
    handle = await service._free_handle(work.connection, name)
    sandbox_policy = "private" if needs_sandbox or needs_desktop else "none"
    sandbox = {"network": "off", "desktop": needs_desktop}
    await work.connection.execute(
        """INSERT INTO bots
             (id,space_id,parent_bot_id,name,handle,description_for_bots,instructions,
              model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,
              created_by_user_id,created_by_bot_id)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,'active',$12,$13,$14)""",
        identifier,
        claim.space,
        parent["id"],
        name,
        handle,
        description,
        instructions,
        model.connection_id,
        model.model,
        sandbox_policy,
        json.dumps(sandbox),
        parent["depth"] + 1,
        claim.user,
        claim.bot,
    )
    await service._add_tree(work.connection, claim.space, identifier, parent)
    await service._grant_defaults(
        work.connection, Access(claim.space, claim.user), identifier, parent
    )
    await _write_grants(work, claim, identifier, grants)
    await _audit(work, claim, "bot.created", identifier)
    row = await work.connection.fetchrow("SELECT * FROM bots WHERE id=$1", identifier)
    if row is None:
        raise RuntimeError("The created bot could not be read.")
    return await _describe(work, row)


async def _change(
    work: TenantWork,
    service: Bots,
    claim: Claim,
    policy: Policy,
    caller: asyncpg.Record,
    target: asyncpg.Record,
    args: dict[str, object],
) -> dict[str, object]:
    parent = await work.connection.fetchrow(
        "SELECT * FROM bots WHERE id=$1 AND status<>'removed' FOR UPDATE", target["parent_bot_id"]
    )
    if parent is None:
        raise BotProblem("The bot's parent is no longer available.")
    name = _optional_text(args, "name")
    description = _optional_text(args, "description", allow_empty=True)
    instructions = _optional_text(args, "instructions", allow_empty=True)
    current_name = name if name is not None else cast(str, target["name"])
    current_description = (
        description if description is not None else cast(str, target["description_for_bots"])
    )
    current_instructions = (
        instructions if instructions is not None else cast(str, target["instructions"])
    )
    service._validate_text(current_name, current_description, current_instructions)
    settings = _object(
        await work.connection.fetchval("SELECT settings FROM spaces WHERE id=$1", claim.space)
    )
    model = await _resolve_model(work, target, args, settings, adding=False)
    requested = _tools(args)
    grants = await _resolve_tools(work, claim.bot, parent["id"], requested, policy)
    needs_sandbox, needs_desktop = _sandbox_needs(grants)
    if needs_desktop and not policy.enabled("AllowDesktopSandboxes"):
        raise BotProblem("This server does not offer sandboxes with a screen.")
    handle = target["handle"]
    if name is not None and not target["handle_chosen"]:
        handle = await service._free_handle(work.connection, current_name)
    sandbox_policy = target["sandbox_policy"]
    sandbox = _object(target["sandbox_settings"])
    if (needs_sandbox or needs_desktop) and sandbox_policy == "none":
        sandbox_policy = "private"
    if needs_desktop:
        sandbox["desktop"] = True
    status = args.get("status", target["status"])
    if status not in {"active", "paused"}:
        raise BotProblem("The argument status is active or paused.")
    await work.connection.execute(
        """UPDATE bots SET name=$2,handle=$3,description_for_bots=$4,instructions=$5,
                  model_connection_id=$6,model=$7,sandbox_policy=$8,sandbox_settings=$9::jsonb,
                  status=$10 WHERE id=$1""",
        target["id"],
        current_name,
        handle,
        current_description,
        current_instructions,
        model.connection_id,
        model.model,
        sandbox_policy,
        json.dumps(sandbox),
        status,
    )
    await _write_grants(work, claim, target["id"], grants)
    await _audit(work, claim, "bot.updated", target["id"])
    if status != target["status"]:
        await _audit(
            work, claim, "bot.resumed" if status == "active" else "bot.paused", target["id"]
        )
    changed = await work.connection.fetchrow("SELECT * FROM bots WHERE id=$1", target["id"])
    if changed is None:
        raise RuntimeError("The changed bot could not be read.")
    return await _describe(work, changed)


async def _remove(
    work: TenantWork,
    service: Bots,
    claim: Claim,
    target: asyncpg.Record,
    args: dict[str, object],
) -> dict[str, object]:
    choice = args.get("beneath")
    if choice is not None and choice not in {"remove", "keep"}:
        raise BotProblem("The argument beneath is remove or keep, as the person chose.")
    children = await work.connection.fetch(
        "SELECT * FROM bots WHERE parent_bot_id=$1 AND status<>'removed' ORDER BY name,id FOR UPDATE",
        target["id"],
    )
    if children and choice is None:
        noun = "bot" if len(children) == 1 else "bots"
        raise BotProblem(
            f"{target['name']} has {len(children)} {noun} directly beneath it. Ask the person whether they are removed or kept."
        )
    moved: list[UUID] = []
    if choice == "remove":
        descendants = await work.connection.fetch(
            "SELECT descendant_bot_id FROM bot_ancestors WHERE ancestor_bot_id=$1 AND distance>0",
            target["id"],
        )
        moved = [row["descendant_bot_id"] for row in descendants]
        removed = [target["id"], *moved]
        await work.connection.execute(
            "UPDATE bots SET status='removed' WHERE id=ANY($1::uuid[])", removed
        )
        await work.connection.execute(
            "DELETE FROM bot_sandbox_shares WHERE bot_id=ANY($1::uuid[]) OR shared_with_bot_id=ANY($1::uuid[])",
            removed,
        )
    else:
        ceilings = {
            row["tool_id"]: row["effect"]
            for row in await work.connection.fetch(
                "SELECT tool_id,effect FROM effective_grants($1)", target["id"]
            )
        }
        for child in children:
            moved.append(child["id"])
            branch = await work.connection.fetch(
                "SELECT descendant_bot_id FROM bot_ancestors WHERE ancestor_bot_id=$1", child["id"]
            )
            branch_ids = [row["descendant_bot_id"] for row in branch]
            await service._constrain_grants(work.connection, child["id"], ceilings)
            await work.connection.execute(
                "DELETE FROM bot_ancestors WHERE ancestor_bot_id=$1 AND descendant_bot_id=ANY($2::uuid[])",
                target["id"],
                branch_ids,
            )
            await work.connection.execute(
                """UPDATE bot_ancestors SET distance=distance-1
                     WHERE descendant_bot_id=ANY($1::uuid[]) AND ancestor_bot_id IN
                       (SELECT ancestor_bot_id FROM bot_ancestors WHERE descendant_bot_id=$2 AND distance>0)""",
                branch_ids,
                target["id"],
            )
            await work.connection.execute(
                "UPDATE bots SET depth=depth-1 WHERE id=ANY($1::uuid[])", branch_ids
            )
            await work.connection.execute(
                "UPDATE bots SET parent_bot_id=$2 WHERE id=$1", child["id"], target["parent_bot_id"]
            )
        await work.connection.execute("UPDATE bots SET status='removed' WHERE id=$1", target["id"])
        await work.connection.execute(
            "DELETE FROM bot_sandbox_shares WHERE bot_id=$1 OR shared_with_bot_id=$1", target["id"]
        )
    await retire_live_for_owners(
        work, removed if choice == "remove" else [target["id"]], service.policy
    )
    await _audit(work, claim, "bot.removed", target["id"])
    return {
        "id": str(target["id"]),
        "name": target["name"],
        "status": "removed",
        "beneath": choice if moved and choice is not None else None,
        "bots_beneath": [str(item) for item in moved] or None,
    }


async def _resolve_model(
    work: TenantWork,
    fallback: asyncpg.Record,
    args: dict[str, object],
    settings: dict[str, object],
    *,
    adding: bool,
) -> _Model:
    model_query = _optional_text(args, "model")
    connection_query = _optional_text(args, "connection")
    if model_query is None and connection_query is None:
        defaults = settings.get("bot_defaults") if adding else None
        defaults = defaults if isinstance(defaults, dict) else {}
        raw_connection = defaults.get("model_connection_id")
        raw_model = defaults.get("model")
        connection_id = (
            UUID(raw_connection)
            if isinstance(raw_connection, str)
            else cast(UUID, fallback["model_connection_id"])
        )
        model = (
            raw_model if isinstance(raw_model, str) and raw_model else cast(str, fallback["model"])
        )
        row = await work.connection.fetchrow(
            "SELECT id,name FROM model_connections WHERE id=$1", connection_id
        )
        if row is None:
            connection_id = fallback["model_connection_id"]
            model = fallback["model"]
            row = await work.connection.fetchrow(
                "SELECT id,name FROM model_connections WHERE id=$1", connection_id
            )
        if row is None:
            raise BotProblem("Choose a usable model for the bot.")
        display = await work.connection.fetchval(
            "SELECT display_name FROM model_catalog WHERE model_connection_id=$1 AND model=$2",
            connection_id,
            model,
        )
        return _Model(connection_id, row["name"], model, display or model)
    connections = await work.connection.fetch(
        "SELECT * FROM model_connections WHERE status<>'disabled' ORDER BY name,id"
    )
    selected = connections
    if connection_query is not None:
        selected = [
            row
            for row in connections
            if str(row["id"]).casefold() == connection_query.casefold()
            or row["name"].casefold() == connection_query.casefold()
        ]
        if len(selected) != 1:
            raise BotProblem(f'Choose one usable model connection matching "{connection_query}".')
    identifiers = [row["id"] for row in selected]
    catalog = await work.connection.fetch(
        """SELECT model_connection_id,model,display_name FROM model_catalog
             WHERE model_connection_id=ANY($1::uuid[]) AND state='available'""",
        identifiers,
    )
    candidates = catalog
    if model_query is not None:
        candidates = [
            row
            for row in catalog
            if row["model"].casefold() == model_query.casefold()
            or row["display_name"].casefold() == model_query.casefold()
        ]
    elif len(selected) == 1:
        preferred = fallback["model"]
        candidates = [row for row in catalog if row["model"] == preferred]
        if not candidates and selected[0]["default_model"]:
            candidates = [row for row in catalog if row["model"] == selected[0]["default_model"]]
        if not candidates and len(catalog) == 1:
            candidates = catalog
    if len(candidates) != 1:
        raise BotProblem("Choose one usable model and connection for the bot.")
    entry = candidates[0]
    connection = next(row for row in selected if row["id"] == entry["model_connection_id"])
    return _Model(connection["id"], connection["name"], entry["model"], entry["display_name"])


async def _resolve_tools(
    work: TenantWork,
    caller: UUID,
    parent: UUID,
    requested: list[str] | None,
    policy: Policy,
) -> list[tuple[asyncpg.Record, str]]:
    if not requested:
        return []
    rows = await work.connection.fetch(
        """SELECT t.*,c.name AS connection_name,c.slug,c.status AS connection_status,c.trust
             FROM tools t LEFT JOIN tool_connections c ON c.id=t.tool_connection_id
            WHERE t.state='available'
              AND (t.source_kind<>'builtin' OR t.name NOT LIKE 'board.%' OR
                   ($1 AND EXISTS (SELECT FROM spaces WHERE id=sys.current_space()
                       AND coalesce(settings->'allow_project_boards','true'::jsonb)='true'::jsonb)))
            ORDER BY t.name,t.id""",
        policy.enabled("AllowProjectBoards"),
    )
    labels = mcp_names(
        (row["id"], row["slug"], row["name"])
        for row in rows
        if row["tool_connection_id"] is not None and row["slug"] is not None
    )
    caller_effects = {
        row["tool_id"]: row["effect"]
        for row in await work.connection.fetch(
            "SELECT tool_id,effect FROM effective_grants($1)", caller
        )
    }
    parent_effects = (
        caller_effects
        if parent == caller
        else {
            row["tool_id"]: row["effect"]
            for row in await work.connection.fetch(
                "SELECT tool_id,effect FROM effective_grants($1)", parent
            )
        }
    )
    metadata = {item.name: item for item in builtins(boards=True)}
    resolved: dict[UUID, asyncpg.Record] = {}
    for raw in requested:
        query = raw.strip().casefold()
        if not query:
            continue
        group = _CAPABILITIES.get(query)
        matches = []
        for row in rows:
            name = cast(str, row["name"])
            label = labels.get(row["id"])
            exact = name.casefold() == query or (label is not None and label.casefold() == query)
            grouped = group is not None and any(
                name == prefix or (prefix.endswith(".") and name.startswith(prefix))
                for prefix in group
            )
            if exact or grouped:
                matches.append(row)
        if not matches:
            raise BotProblem(f'No available tool matches "{raw.strip()}".')
        if group is None and len(matches) > 1:
            raise BotProblem(f'More than one available tool matches "{raw.strip()}".')
        for row in matches:
            resolved[row["id"]] = row
    grants: list[tuple[asyncpg.Record, str]] = []
    for row in resolved.values():
        if row["name"] in _CREW:
            raise BotProblem(f"Bots cannot grant the crew tool {row['name']}.")
        if row["tool_connection_id"] is not None and (
            not policy.enabled("AllowToolConnections") or row["connection_status"] == "disabled"
        ):
            raise BotProblem(f"The connection for {row['name']} is disabled or unavailable.")
        if row["name"].startswith("web.") and not policy.enabled("AllowWebTools"):
            raise BotProblem(f"This server does not offer {row['name']}.")
        if row["name"] == "image.create" and not policy.enabled("AllowImageGeneration"):
            raise BotProblem(f"This server does not offer {row['name']}.")
        caller_effect = caller_effects.get(row["id"])
        parent_effect = parent_effects.get(row["id"])
        if caller_effect not in {"ask", "allow"} or parent_effect not in {"ask", "allow"}:
            raise BotProblem(f"The caller or parent does not have the tool {row['name']}.")
        effect = min((caller_effect, parent_effect), key=lambda item: _EFFECT[item])
        item = metadata.get(row["name"])
        if item is not None and item.alwaysAsks:
            effect = "ask"
        grants.append((row, effect))
    return grants


async def _write_grants(
    work: TenantWork,
    claim: Claim,
    bot: UUID,
    grants: list[tuple[asyncpg.Record, str]],
) -> None:
    for tool, effect in grants:
        review = (
            "needs_review"
            if tool["reviewed_definition"] is not None
            or await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM tool_grants WHERE tool_id=$1 AND review_state='needs_review')",
                tool["id"],
            )
            else "current"
        )
        # A bot never issues a direct grant: its grants only narrow along the tree, so they
        # follow whatever an admin later does to an ancestor. A grant whose effect the bot
        # leaves as it is stays untouched, an admin's direct one included; one the bot changes
        # becomes the bot's own narrowing grant. The review state of a stored grant is not
        # rewritten, because choosing an effect is not reading a changed definition.
        await work.connection.execute(
            """INSERT INTO tool_grants
                 (space_id,bot_id,tool_id,effect,review_state,granted_by_bot_id,is_direct)
               VALUES($1,$2,$3,$4,$5,$6,false)
               ON CONFLICT(space_id,bot_id,tool_id) DO UPDATE SET effect=excluded.effect,
                 granted_by_user_id=NULL,granted_by_bot_id=excluded.granted_by_bot_id,
                 is_direct=false
               WHERE tool_grants.effect IS DISTINCT FROM excluded.effect""",
            claim.space,
            bot,
            tool["id"],
            effect,
            review,
            claim.bot,
        )
        await _audit(work, claim, "grant.changed", bot)


async def _describe(work: TenantWork, bot: asyncpg.Record) -> dict[str, object]:
    connection = await work.connection.fetchrow(
        "SELECT name FROM model_connections WHERE id=$1", bot["model_connection_id"]
    )
    display = await work.connection.fetchval(
        "SELECT display_name FROM model_catalog WHERE model_connection_id=$1 AND model=$2",
        bot["model_connection_id"],
        bot["model"],
    )
    tools = await work.connection.fetch(
        """SELECT t.name FROM tool_grants g JOIN tools t ON t.id=g.tool_id
            WHERE g.bot_id=$1 AND g.effect IN ('ask','allow') ORDER BY t.name""",
        bot["id"],
    )
    sandbox = _object(bot["sandbox_settings"])
    return {
        "id": str(bot["id"]),
        "name": bot["name"],
        "handle": bot["handle"],
        "description": bot["description_for_bots"],
        "status": bot["status"],
        "parent_id": str(bot["parent_bot_id"]) if bot["parent_bot_id"] else None,
        "model": bot["model"],
        "model_name": display or bot["model"],
        "connection_id": str(bot["model_connection_id"]),
        "connection": connection["name"] if connection else None,
        "tools": [row["name"] for row in tools] or None,
        "sandbox": bot["sandbox_policy"] if bot["sandbox_policy"] != "none" else None,
        "desktop": True if sandbox.get("desktop") is True else None,
    }


async def _audit(work: TenantWork, claim: Claim, action: str, target: UUID) -> None:
    await work.connection.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
           VALUES($1,$2,'bot',$3,$4,'bot',$5,$6::jsonb)""",
        uuid7(),
        claim.space,
        claim.bot,
        action,
        target,
        json.dumps({"for_user_id": str(claim.user)}),
    )


def _required_text(args: dict[str, object], name: str, *, allow_empty: bool = False) -> str:
    if name not in args:
        raise BotProblem(f"The argument {name} is required and must be text.")
    value = args[name]
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise BotProblem(f"The argument {name} is required and must be text.")
    return value if allow_empty else value.strip()


def _optional_text(args: dict[str, object], name: str, *, allow_empty: bool = False) -> str | None:
    if name not in args:
        return None
    value = args[name]
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise BotProblem(f"The argument {name} must be text.")
    return value if allow_empty else value.strip()


def _uuid(args: dict[str, object], name: str) -> UUID:
    value = _optional_uuid(args, name)
    if value is None:
        raise BotProblem(f"The argument {name} is required and must be a bot's id.")
    return value


def _optional_uuid(args: dict[str, object], name: str) -> UUID | None:
    if name not in args:
        return None
    try:
        return UUID(str(args[name]))
    except ValueError as failure:
        raise BotProblem(f"The argument {name} must be a bot's id.") from failure


def _tools(args: dict[str, object]) -> list[str] | None:
    if "tools" not in args or args["tools"] is None:
        return None
    raw = args["tools"]
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        values = cast(list[str], raw)
    else:
        raise BotProblem("The argument tools must be a list of tool or capability names.")
    cleaned = [item.strip() for item in values if item.strip()]
    return cleaned or None


def _object(value: object) -> dict[str, object]:
    if isinstance(value, str):
        value = json.loads(value)
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _sandbox_needs(grants: list[tuple[asyncpg.Record, str]]) -> tuple[bool, bool]:
    names = {cast(str, row["name"]) for row, _ in grants}
    desktop = any(name.startswith("computer.") for name in names)
    sandbox = desktop or any(name.startswith("sandbox.") for name in names)
    return sandbox, desktop


def _trusted_read(tool: asyncpg.Record) -> bool:
    annotations = _object(tool["annotations"])
    return bool(
        tool["trust"] == "trusted"
        and tool["reviewed_definition"] is None
        and annotations.get("readOnlyHint") is True
        and annotations.get("destructiveHint") is not True
    )
