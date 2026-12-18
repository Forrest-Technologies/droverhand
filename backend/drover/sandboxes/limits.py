"""Deployment limits shared by sandbox lifecycle and file operations."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from uuid import UUID

from drover.data import TenantWork
from drover.policy import Policy

_DEFAULT_RETENTION_DAYS = 7


def sandbox_file_bytes(policy: Policy) -> int:
    """Return the largest sandbox file this deployment permits."""
    return policy.limit("MaxSandboxFileBytes")


def sandbox_retention(policy: Policy) -> timedelta:
    """Match the legacy seven-day recovery default under the deployment ceiling."""
    raw = policy.values["MaxSandboxRetentionDays"]
    days = _DEFAULT_RETENTION_DAYS if raw == "No limit" else int(raw)
    return timedelta(days=max(1, min(days, _DEFAULT_RETENTION_DAYS)))


async def retire_live_for_owners(
    work: TenantWork,
    owner_ids: Iterable[UUID],
    policy: Policy,
) -> tuple[UUID, ...]:
    """Retire live sandboxes in the caller's tenant transaction for later sweeping."""
    owners = tuple(dict.fromkeys(owner_ids))
    if not owners:
        return ()
    rows = await work.connection.fetch(
        """UPDATE sandboxes SET state='retiring',retire_after=clock_timestamp()+$2,
               paused_by_person_at=NULL
             WHERE owner_bot_id=ANY($1::uuid[]) AND state IN ('running','paused')
             RETURNING owner_bot_id""",
        owners,
        sandbox_retention(policy),
    )
    return tuple(row["owner_bot_id"] for row in rows)
