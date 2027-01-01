"""Space administrators see shared throughput. Personal plans always belong to the viewer."""

import asyncio
import json
from uuid import UUID

import aiohttp

from drover.data import DatabasePool, TenantScope
from drover.models.catalog import openai_key
from drover.models.connections import PLAN_KINDS, PROVIDER_NAMES
from drover.policy import Policy
from drover.providers import ProviderError
from drover.providers.quotas import Quotas
from drover.signins.service import plan_limits
from drover.vault import Vault


async def limits(
    pool: DatabasePool,
    scope: TenantScope,
    space: UUID,
    viewer: UUID,
    manage: bool,
    vault: Vault | None,
    policy: Policy,
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    plans: list[tuple[Quotas, dict[str, object]]] = []
    async with scope.begin() as work:
        rows = await work.connection.fetch(
            """SELECT c.id,c.name,c.kind,c.auth_kind,c.base_url,c.quota_windows AS shared,
                      s.id AS login,s.quota_windows AS personal,s.quota_generation
               FROM model_connections c LEFT JOIN model_connection_credentials s
                 ON s.model_connection_id=c.id AND s.audience_user_id=$1 AND s.status='active'
               WHERE c.status<>'disabled' AND (s.id IS NOT NULL OR ($2 AND c.secret_id IS NOT NULL))
               ORDER BY c.name,c.id""",
            viewer,
            manage,
        )
    for row in rows:
        if not policy.offers(row["kind"]):
            continue
        personal = row["kind"] in PLAN_KINDS
        if personal:
            if not row["login"] or policy.values["SubscriptionSignIn"] != "Available":
                continue
        elif not manage or not openai_key(row):
            continue
        snapshot = json.loads(row["personal" if personal else "shared"] or "{}")
        entry: dict[str, object] = {
            "id": row["id"],
            "connection": row["name"],
            "personal": personal,
            "provider": PROVIDER_NAMES[row["kind"] if personal else "openai"],
            "model": None if personal else snapshot.get("model"),
            "windows": snapshot.get("windows", []),
            "refresh": "runs",
        }
        result.append(entry)
        if personal and vault:
            plans.append(
                (
                    Quotas(row["id"], row["kind"], row["quota_generation"]),
                    entry,
                )
            )

    async def refresh(reading: Quotas, item: dict[str, object]) -> None:
        if not vault:
            return
        item["refresh"] = "unavailable"
        try:
            if not await plan_limits(pool, scope, space, viewer, vault, reading):
                item["refresh"] = "runs"
                return
        except (ProviderError, ValueError, OSError, aiohttp.ClientError):
            reading.windows.clear()

        # A run or a new sign-in can finish during the provider request. Merge only
        # with the current reading for this same login, including on a failed refresh.
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                """SELECT quota_windows FROM model_connection_credentials
                   WHERE model_connection_id=$1 AND audience_user_id=$2 AND quota_generation=$3
                     AND status='active' FOR UPDATE""",
                reading.connection,
                viewer,
                reading.generation,
            )
            if not row:
                item["windows"] = []
                return
            latest = json.loads(row["quota_windows"] or "{}")
            previous = latest.get("windows", [])
            item["windows"] = previous
            if not reading.windows:
                return
            windows = list(reading.windows.values())
            checked = max(str(w["checkedAt"]) for w in windows)
            if latest.get("checkedAt", "") >= checked:
                return
            # Copilot can omit the separate limits on model requests.
            older = [
                w
                for w in previous
                if reading.kind == "copilot_signin"
                and w["label"] in ("Session", "Weekly")
                and w["label"] not in reading.windows
            ]
            snapshot = {"checkedAt": checked, "windows": windows + older}
            await work.connection.execute(
                """UPDATE model_connection_credentials SET quota_windows=$4::jsonb
                   WHERE model_connection_id=$1 AND audience_user_id=$2 AND quota_generation=$3""",
                reading.connection,
                viewer,
                reading.generation,
                json.dumps(snapshot),
            )
            await work.commit()
        item["refresh"] = "partial" if older else "live"
        item["windows"] = snapshot["windows"]

    await asyncio.gather(*(refresh(*task) for task in plans))
    return result
