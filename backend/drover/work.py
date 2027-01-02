"""Shared project movement. Private chats never write last_moved_at."""

from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy

LEGACY_STAGE = (
    "Project boards now use Planned, Working, Blocked, and Complete. Update your app and try again."
)
STAGES = frozenset({"planned", "working", "blocked", "complete", "dropped"})
LEGACY = frozenset({"backlog", "ready", "review", "done"})


def boards_disabled() -> Problem:
    return Problem(404, "Project boards are off in this space.", "boards_disabled")


def require_stage(stage: str) -> str:
    if stage in LEGACY:
        raise Problem(400, LEGACY_STAGE)
    if stage not in STAGES:
        raise Problem(400, "Choose Planned, Working, Blocked, Complete, or Dropped.")
    return stage


async def touch_project(work: TenantWork, project: UUID) -> None:
    await work.connection.execute(
        "UPDATE projects SET last_moved_at=now() WHERE id=$1",
        project,
    )


async def touch_shared_thread(work: TenantWork, thread: UUID) -> None:
    await work.connection.execute(
        """UPDATE projects p SET last_moved_at=now() FROM threads t
           WHERE t.id=$1 AND t.project_id=p.id AND t.audience_user_id=sys.everyone()""",
        thread,
    )


async def touch_contended_project(
    pool: DatabasePool,
    space: UUID,
    user: UUID,
    project_id: UUID | None,
    audience_user_id: UUID | None,
    touched_project_id: UUID | None,
) -> None:
    """Retry a shared-project stamp after the thread lock is released."""
    if (
        project_id is None
        or audience_user_id is None
        or audience_user_id.int != 0
        or touched_project_id is not None
    ):
        return
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        await work.connection.execute(
            "UPDATE projects SET last_moved_at=now() WHERE id=$1",
            project_id,
        )
        await work.commit()


async def require_boards(work: TenantWork, policy: Policy) -> str:
    from drover.projects import boards_allowed

    settings = await work.connection.fetchval(
        "SELECT settings FROM spaces WHERE id=sys.current_space()"
    )
    if not settings or not boards_allowed(policy, settings):
        raise boards_disabled()
    return str(settings)
