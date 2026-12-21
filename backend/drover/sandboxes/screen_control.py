"""Exclusive live-screen control, stored so the worker and every API process see the same holder."""

from __future__ import annotations

from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.sandboxes.runtime import SandboxRefusal

LEASE_SECONDS = 20
HELD = "Another person has control of this screen."
NOT_HELD = "Take control of this screen before sending input."
_HELD_BOT = "A person has control of this screen."


def blocks(holder: UUID | None, user: UUID, *, of_a_run: bool) -> bool:
    return holder is not None and (of_a_run or holder != user)


async def take(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    sandbox: UUID,
    session: UUID,
    viewer: UUID,
) -> None:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        held = await work.connection.fetchval(
            """INSERT INTO sandbox_screen_controls
                 (space_id,sandbox_id,user_id,session_id,viewer_id,taken_at,expires_at)
               VALUES($1,$2,$3,$4,$5,now(),now()+make_interval(secs=>$6))
               ON CONFLICT (space_id, sandbox_id) DO UPDATE
                 SET user_id=EXCLUDED.user_id, session_id=EXCLUDED.session_id,
                     viewer_id=EXCLUDED.viewer_id, taken_at=now(),
                     expires_at=EXCLUDED.expires_at
                 WHERE sandbox_screen_controls.expires_at <= now()
                    OR (sandbox_screen_controls.user_id=EXCLUDED.user_id
                        AND sandbox_screen_controls.viewer_id=EXCLUDED.viewer_id)
               RETURNING viewer_id""",
            space,
            sandbox,
            user,
            session,
            viewer,
            LEASE_SECONDS,
        )
        await work.commit()
    if held is None:
        raise SandboxRefusal(409, HELD)


async def release(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    sandbox: UUID,
    viewer: UUID,
) -> None:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        await work.connection.execute(
            """DELETE FROM sandbox_screen_controls
               WHERE sandbox_id=$1 AND user_id=$2 AND viewer_id=$3""",
            sandbox,
            user,
            viewer,
        )
        await work.commit()


async def renew(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    sandbox: UUID,
    viewer: UUID,
) -> bool:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        updated = await work.connection.fetchval(
            """UPDATE sandbox_screen_controls
               SET expires_at=now()+make_interval(secs=>$4)
               WHERE sandbox_id=$1 AND user_id=$2 AND viewer_id=$3 AND expires_at > now()
               RETURNING viewer_id""",
            sandbox,
            user,
            viewer,
            LEASE_SECONDS,
        )
        await work.commit()
    return updated is not None


async def holds(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    sandbox: UUID,
    viewer: UUID,
) -> bool:
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        found = await work.connection.fetchval(
            """SELECT true FROM sandbox_screen_controls
               WHERE sandbox_id=$1 AND user_id=$2 AND viewer_id=$3 AND expires_at > now()""",
            sandbox,
            user,
            viewer,
        )
        await work.commit()
    return bool(found)


async def held_for_bot(work: TenantWork, run_id: UUID) -> bool:
    """Whether a person holds exclusive live control of this run's sandbox."""
    return bool(
        await work.connection.fetchval(
            """WITH current AS (
                 SELECT coalesce(
                   (SELECT path.ancestor_bot_id FROM bot_ancestors path
                    JOIN bots above ON above.id=path.ancestor_bot_id
                    WHERE b.sandbox_policy='subtree' AND path.descendant_bot_id=b.id
                      AND above.sandbox_policy='subtree'
                    ORDER BY path.distance DESC LIMIT 1), b.id) AS owner_id
                 FROM runs r JOIN bots b ON b.id=r.bot_id
                 WHERE r.id=$1
               )
               SELECT EXISTS(
                 SELECT 1 FROM current
                 JOIN sandboxes s ON s.owner_bot_id=current.owner_id
                   AND s.state IN ('creating','running','paused')
                 JOIN sandbox_screen_controls c ON c.sandbox_id=s.id AND c.expires_at > now())""",
            run_id,
        )
    )


def bot_refusal() -> str:
    return _HELD_BOT
