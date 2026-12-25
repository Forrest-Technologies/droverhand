"""A bot asks a person to connect a catalog tool server. The call contacts nothing."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from drover.agents.governance import JsonValue
from drover.data import TenantWork
from drover.mcp.tool_catalog import catalog, entry_by_id
from drover.policy import Policy
from drover.worker.ledger import Claim

SUGGEST = "tools.suggest_connection"
_SHOWN = "A card was shown. The person decides."
_UNKNOWN = "There is no such entry."
_OFF = "This server does not allow adding tool servers."


async def suggest(
    work: TenantWork,
    policy: Policy,
    claim: Claim,
    arguments: dict[str, object],
) -> dict[str, JsonValue]:
    if not policy.enabled("AllowToolConnections"):
        return {"error": _OFF}
    entry_id = arguments.get("entry_id")
    if not isinstance(entry_id, str) or not entry_id.strip():
        return {"error": _UNKNOWN}
    entry = entry_by_id(policy, entry_id.strip())
    if entry is None:
        return {"error": _UNKNOWN}
    prior = await work.connection.fetch(
        """SELECT result FROM tool_calls
            WHERE run_id=$1 AND tool_name=ANY($2::text[]) AND status='completed'""",
        claim.run,
        [SUGGEST, "tools_suggest_connection"],
    )
    if any(_shown(row["result"], entry.id) for row in prior):
        return {"message": _SHOWN, "entryId": entry.id, "repeat": True}
    return {
        "message": _SHOWN,
        "entryId": entry.id,
        "name": entry.name,
        "purpose": entry.purpose,
        "publisher": entry.publisher,
        "host": urlsplit(entry.url).hostname,
        "auth": entry.auth,
        "reason": _reason(arguments.get("reason")),
        "repeat": False,
    }


async def offered_description(work: TenantWork, policy: Policy, description: str) -> str:
    """Append catalog ids the model may name. The text is DroverHand's or the operator's, not a server's."""
    connected = {
        row["catalog_entry_id"]
        for row in await work.connection.fetch(
            """SELECT catalog_entry_id FROM tool_connections
                WHERE status<>'disabled' AND catalog_entry_id IS NOT NULL"""
        )
    }
    lines = [
        f"{entry.id}: {entry.name}. {entry.purpose}"
        for entry in catalog(policy)
        if entry.id not in connected
    ][:40]
    if not lines:
        return description + " No ready tool server is waiting to be connected."
    return description + " Ready entries: " + " ".join(lines)


def _reason(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:200]


def _shown(result: object, entry_id: str) -> bool:
    value: object = result
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return False
    return isinstance(value, dict) and value.get("entryId") == entry_id and "error" not in value
