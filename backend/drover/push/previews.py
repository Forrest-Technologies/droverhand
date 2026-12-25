"""Short-lived notification references. The relay never receives the device proof."""

import base64
import hashlib
import hmac
import json
import time
from uuid import UUID

from drover.data import DatabasePool
from drover.http import Problem
from drover.push.service import Devices
from drover.vault import Vault

_EMPTY = UUID(int=0)
_PURPOSE = "notification-preview-v1"


def digest(key: str, stamp: str) -> bytes:
    try:
        value = UUID(key)
        if value.version != 4:
            raise ValueError
    except ValueError:
        raise Problem(403) from None
    return hashlib.sha256(value.bytes + stamp.encode()).digest()


def reference(
    vault: Vault,
    user: UUID,
    registration: UUID,
    session: UUID,
    space: UUID,
    thread: UUID,
    run: UUID,
    kind: str,
) -> str:
    data = json.dumps(
        [
            int(time.time()),
            user.hex,
            registration.hex,
            session.hex,
            space.hex,
            thread.hex,
            run.hex,
            kind,
        ]
    )
    sealed = vault.seal(_EMPTY, _EMPTY, _EMPTY, _PURPOSE, data.ljust(288))
    return base64.urlsafe_b64encode(sealed).decode()


async def lookup(
    pool: DatabasePool, vault: Vault, ref: str, key: str, detailed: bool
) -> dict[str, object]:
    if not ref or len(ref) > 512 or len(key) != 36:
        raise Problem(403)
    try:
        raw = base64.b64decode(ref, altchars=b"-_", validate=True)
        issued, owner, registration, session, space, thread, run, kind = json.loads(
            vault.open(_EMPTY, _EMPTY, _EMPTY, _PURPOSE, raw)
        )
    except ValueError:
        raise Problem(403) from None
    if not 0 <= time.time() - issued <= 3600:
        raise Problem(403)
    devices = Devices(pool, UUID(owner))
    async with devices.scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT r.preview_digest, u.security_stamp FROM expo_push_registrations r
            JOIN user_sessions s ON s.id=r.preview_session AND s.user_id=r.user_id
            JOIN users u ON u.id=r.user_id
            WHERE r.id=$1 AND r.preview_session=$2 AND r.user_id=$3
            AND s.last_seen_at > now() - interval '14 days' AND s.created_at > now() - interval '14 days'""",
            UUID(registration),
            UUID(session),
            devices.user,
        )
        if (
            not row
            or not row["preview_digest"]
            or not row["security_stamp"]
            or not hmac.compare_digest(row["preview_digest"], digest(key, row["security_stamp"]))
        ):
            raise Problem(403)
    text = await devices.wake_text(UUID(space), kind, UUID(thread), detailed, UUID(run))
    if not text or not text["notifies"]:
        raise Problem(404)
    if detailed and text["botId"] == text["spaceId"]:
        text["botName"] = text["conversationTitle"] or "New chat"
    if kind != "run.failed":
        text["conversationTitle"] = None
    return {
        "kind": kind,
        **{
            k: text[k]
            for k in (
                "botId",
                "botName",
                "threadId",
                "spaceId",
                "replyText",
                "approvalTool",
                "conversationTitle",
            )
        },
    }
