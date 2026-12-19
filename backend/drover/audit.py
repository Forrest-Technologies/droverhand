"""One audit entry for one change, written on the connection that makes the change.

The entry is a statement of the caller's open transaction, so a change and its entry commit or
roll back together. Values are stored as the audit log always held them: snake_case names, ids
as text, and only the values that differ.
"""

import json
from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

from drover.ids import uuid7

type Snapshot = Mapping[str, object]


class _Executes(Protocol):
    async def execute(self, query: str, *args: object) -> str: ...


def changes(before: Snapshot | None, after: Snapshot | None) -> dict[str, dict[str, object]]:
    """Each value that differs, as it was and as it is. A name only one side holds was null."""
    was, now = before or {}, after or {}
    return {
        name: {"before": was.get(name), "after": now.get(name)}
        for name in dict.fromkeys((*was, *now))
        if was.get(name) != now.get(name)
    }


async def record(
    connection: _Executes,
    space: UUID,
    user: UUID,
    action: str,
    target_kind: str,
    target: UUID,
    before: Snapshot | None = None,
    after: Snapshot | None = None,
    about: Snapshot | None = None,
    *,
    bot: UUID | None = None,
) -> bool:
    """Writes the entry and returns true, or writes nothing when two snapshots hold the same.

    `about` identifies what changed beyond the target, such as a schedule of the bot. A bot is
    the entry's actor when it made the change, and the person whose authority it used is kept
    beside the change as `for_user_id`. Never pass a secret, a call address or a hash.
    """
    differing = changes(before, after)
    if not differing and (before is not None or after is not None):
        return False
    data: dict[str, object] = {**(about or {}), "changes": differing}
    if bot is not None:
        data["for_user_id"] = str(user)
    await connection.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8::jsonb)""",
        uuid7(),
        space,
        "user" if bot is None else "bot",
        user if bot is None else bot,
        action,
        target_kind,
        target,
        json.dumps(data, separators=(",", ":")),
    )
    return True
