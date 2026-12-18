"""Token-first lookup of current tenant-scoped sandbox network rules."""

from __future__ import annotations

import json
from typing import cast
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.egress.policy import EgressGrant, NetworkPolicy
from drover.egress.tokens import EgressTokens
from drover.policy import Policy


class EgressDirectory:
    def __init__(self, pool: DatabasePool, tokens: EgressTokens, policy: Policy) -> None:
        self._pool = pool
        self._tokens = tokens
        self._policy = policy

    async def find(self, sandbox_id: UUID, token: str) -> EgressGrant | None:
        if not self._tokens.verify(sandbox_id, token):
            return None
        async with TenantScope(self._pool.raw_pool, TenantContext()).begin() as work:
            space = await work.connection.fetchval(
                "SELECT sys.broker_space_for_sandbox($1)", sandbox_id
            )
        if space is None:
            return None
        space_id = cast("UUID", space)
        async with TenantScope(self._pool.raw_pool, TenantContext(space_id)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT s.state,b.sandbox_settings
                     FROM sandboxes s JOIN bots b ON b.id=s.owner_bot_id AND b.space_id=s.space_id
                    WHERE s.id=$1""",
                sandbox_id,
            )
        if row is None or row["state"] not in ("running", "paused"):
            return None
        settings = row["sandbox_settings"]
        if isinstance(settings, str):
            try:
                settings = json.loads(settings)
            except json.JSONDecodeError:
                return None
        if not isinstance(settings, dict):
            return None
        access = settings.get("network", "off")
        if access not in ("off", "allowlist", "open"):
            access = "off"
        hosts = settings.get("allowedHosts")
        allowed = tuple(str(value) for value in hosts) if isinstance(hosts, list) else ()
        network = NetworkPolicy(access, allowed).normalized()
        if network.access == "open" and not self._policy.enabled("AllowOpenSandboxNetwork"):
            network = NetworkPolicy("off")
        return EgressGrant(space_id, sandbox_id, network)
