"""Explicit project work. The attempt lives on the run and never appears on the board."""

import json
from uuid import UUID

import asyncpg

from drover.catalog import builtins
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.projects import boards_allowed
from drover.work import touch_project

NAMES = frozenset({"board.read", "board.plan", "board.report"})
_REQUIRED = {
    t.name: t.definitionHash
    for t in builtins(boards=True)
    if t.name in {"board.read", "board.report"}
}


async def hold_consent(work: TenantWork) -> bool:
    """Serialize new attempts with revocation triggers, never wait while holding a run lock."""
    return bool(
        await work.connection.fetchval(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(sys.current_space()::text, 2176))"
        )
    )


async def permitted(work: TenantWork, bot: UUID) -> bool:
    rows = await work.connection.fetch(
        """SELECT t.name,t.definition_hash FROM effective_grants($1) g
        JOIN tools t ON t.id=g.tool_id AND t.source_kind='builtin' AND t.state='available'
        JOIN bots b ON b.id=$1 AND b.status='active' AND NOT b.is_chat_host
        WHERE g.effect IN ('ask','allow') AND t.name=ANY($2::text[])""",
        bot,
        list(_REQUIRED),
    )
    return {row["name"]: row["definition_hash"] for row in rows} == _REQUIRED


async def queue(
    work: TenantWork,
    project: UUID,
    number: int,
    revision: int,
    bot: UUID,
    retry: int = 0,
    *,
    review: bool = False,
) -> None:
    """Called with a locked, eligible working card. No message is attributed to the principal."""
    db = work.connection
    thread, run = uuid7(), uuid7()
    await db.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,project_id)
        VALUES($1,sys.current_space(),sys.current_user_id(),$2,sys.current_user_id(),$3,'chat',$4)""",
        thread,
        bot,
        f"Card P-{number}",
        project,
    )
    await db.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
        depth,status,tainted,attempt,last_event_seq,requires_call_approval,board_project_id,board_number,board_revision,board_retry,board_review)
        VALUES($1,sys.current_space(),$2,$3,sys.current_user_id(),'message',$1,0,'queued',true,0,1,true,$4,$5,$6,$7,$8)""",
        run,
        thread,
        bot,
        project,
        number,
        revision,
        retry,
        review,
    )
    await db.execute(
        """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
        VALUES(sys.current_space(),$1,1,$1,$2,sys.current_user_id(),'run.queued',$3)""",
        run,
        thread,
        json.dumps(
            {"status": "queued", "reason": None, "error": None, "attempt": 0, "usage": None}
        ),
    )
    await db.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,sys.current_space(),'user',sys.current_user_id(),'board.requested','project',$2,$3)""",
        uuid7(),
        project,
        json.dumps({"number": number, "revision": revision, "botId": str(bot), "retry": retry}),
    )
    await db.execute("SELECT pg_notify('drover_runs','')")


async def request_work(work: TenantWork, project: UUID, card: asyncpg.Record) -> None:
    db = work.connection
    number = card["number"]
    bot = card["bot_id"]
    if not bot or card["stage"] != "planned" or card["blocked"]:
        raise Problem(409, "Choose an unblocked Planned card assigned to a bot.")
    if await db.fetchval(
        """SELECT true FROM board_links l JOIN board_cards p
        ON p.project_id=l.project_id AND p.number=l.parent
        WHERE l.project_id=$1 AND l.child=$2 AND p.stage<>'complete'""",
        project,
        number,
    ):
        raise Problem(409, "Finish every prerequisite before starting this card.")
    if not await hold_consent(work):
        raise Problem(409, "Board access is changing. Try again.")
    if not await permitted(work, bot):
        raise Problem(409, "Grant the assigned bot permission to read and report on cards first.")
    if await db.fetchval(
        """SELECT true FROM runs WHERE board_project_id=$1 AND board_number=$2
        AND status IN ('queued','running','waiting')""",
        project,
        number,
    ):
        raise Problem(409, "Wait for the previous attempt to stop.")
    await db.execute(
        """UPDATE board_cards SET stage='working',revision=revision+1,updated_at=now()
        WHERE project_id=$1 AND number=$2""",
        project,
        number,
    )
    await touch_project(work, project)
    await queue(work, project, number, card["revision"] + 1, bot)


async def revoke(work: TenantWork, project: UUID, number: int | None = None) -> None:
    # A board run has no delegation tools. The normal worker also claims cancelled waiting roots.
    # Human edits take a project lock first. The worker already owns the run, so never
    # wait here for a worker that could need a card lock to settle its attempt.
    try:
        await work.connection.fetch(
            """SELECT id FROM runs WHERE board_project_id=$1
            AND ($2::int IS NULL OR board_number=$2) AND status IN ('queued','running','waiting')
            FOR UPDATE NOWAIT""",
            project,
            number,
        )
    except asyncpg.LockNotAvailableError as exc:
        raise Problem(409, "The bot is updating this card. Try again.") from exc
    if number is None:
        updated = await work.connection.execute(
            """UPDATE board_cards c SET stage='blocked',resume_stage='working',
            blocked='Bot work stopped. Check the card before requesting work again.',
            revision=revision+1,updated_at=now() FROM runs r WHERE r.board_project_id=$1
            AND r.status IN ('queued','running','waiting') AND c.project_id=$1 AND c.number=r.board_number
            AND c.revision=r.board_revision AND c.stage='working' AND c.blocked=''""",
            project,
        )
        if updated != "UPDATE 0":
            await touch_project(work, project)
    await work.connection.execute(
        """UPDATE runs SET cancel_requested_at=now()
        WHERE board_project_id=$1 AND ($2::int IS NULL OR board_number=$2)
        AND status IN ('queued','running','waiting') AND cancel_requested_at IS NULL""",
        project,
        number,
    )


async def current(work: TenantWork, run: asyncpg.Record, policy: Policy) -> bool:
    if (
        run["cancel_requested_at"]
        or not run["board_project_id"]
        or not run["requires_call_approval"]
        or not run["tainted"]
    ):
        return False
    settings = await work.connection.fetchval(
        """SELECT s.settings FROM threads t
        JOIN projects p ON p.id=t.project_id AND p.board_enabled IS DISTINCT FROM false
            AND p.closed_at IS NULL
        JOIN spaces s ON s.id=p.space_id
        JOIN board_cards c ON c.project_id=p.id AND c.number=$3
        JOIN memberships m ON m.space_id=s.id AND m.user_id=sys.current_user_id()
        WHERE t.id=$1 AND t.audience_user_id=m.user_id AND t.owner_user_id=m.user_id
        AND p.id=$2 AND c.revision=$4 AND c.bot_id=$5 AND t.bot_id=c.bot_id AND m.user_id=$6
        AND (cardinality(p.bot_ids)=0 OR c.bot_id=ANY(p.bot_ids))
        AND ($7 OR (c.stage='working' AND c.blocked=''))""",
        run["thread_id"],
        run["board_project_id"],
        run["board_number"],
        run["board_revision"] + int(run["board_reported"]),
        run["bot_id"],
        run["principal_user_id"],
        run["board_reported"],
    )
    if run["board_review"]:
        if (
            not settings
            or not policy.enabled("AllowGitHostEvents")
            or json.loads(settings).get("allow_git_host_events", True) is not True
        ):
            return False
        if not await work.connection.fetchval(
            """SELECT true FROM board_events e
            JOIN board_sources b ON b.id=e.source_id
            JOIN memberships m ON m.id=b.review_member AND m.user_id=sys.current_user_id() AND m.role IN ('owner','admin')
            JOIN git_accounts a ON a.id=b.account_id AND a.token_secret_id IS NULL AND NOT a.token_is_personal
                AND a.host=b.host AND a.external_id=b.installation
            JOIN git_access g ON g.git_account_id=a.id AND g.bot_id=b.review_bot
            WHERE b.project_id=$1 AND e.review_number=$2 AND b.review_bot=$3 AND e.opened>=b.bound_at
              AND g.access IN ('read','write') AND (cardinality(g.repositories)=0 OR lower(split_part(b.name,'/',2))=ANY(g.repositories))
              AND NOT EXISTS (SELECT FROM board_events newer WHERE newer.source_id=b.id AND newer.object_key=e.object_key
                  AND newer.kind IN ('open','closed','merged') AND newer.id<>e.id AND newer.happened>=e.happened)""",
            run["board_project_id"],
            run["board_number"],
            run["bot_id"],
        ):
            return False
    return bool(
        settings and boards_allowed(policy, settings) and await permitted(work, run["bot_id"])
    )


async def finish(
    work: TenantWork, run: asyncpg.Record, policy: Policy, status: str, reason: str | None
) -> bool:
    if status == "waiting" or not run["board_project_id"] or run["board_reported"]:
        return True
    db = work.connection
    if (
        status == "failed"
        and reason in {"lease_lost", "unreachable", "retry_later"}
        and run["board_retry"] < 2
        and not await db.fetchval("SELECT true FROM tool_calls WHERE run_id=$1", run["id"])
        and await hold_consent(work)
        and await db.fetchval(
            "SELECT true FROM projects WHERE id=$1 FOR KEY SHARE SKIP LOCKED",
            run["board_project_id"],
        )
        and await current(work, run, policy)
    ):
        await queue(
            work,
            run["board_project_id"],
            run["board_number"],
            run["board_revision"],
            run["bot_id"],
            run["board_retry"] + 1,
            review=run["board_review"],
        )
        return True
    return await stopped(work, run)


async def stopped(work: TenantWork, run: asyncpg.Record, *, nowait: bool = True) -> bool:
    sql = (
        """SELECT true FROM projects WHERE id=$1 AND board_enabled IS DISTINCT FROM false
           AND closed_at IS NULL FOR UPDATE NOWAIT"""
        if nowait
        else """SELECT true FROM projects WHERE id=$1 AND board_enabled IS DISTINCT FROM false
           AND closed_at IS NULL FOR UPDATE"""
    )
    try:
        async with work.connection.transaction():
            locked = await work.connection.fetchval(sql, run["board_project_id"])
            if not locked:
                return True
            await work.connection.fetchval(
                "SELECT true FROM board_cards WHERE project_id=$1 AND number=$2 FOR NO KEY UPDATE",
                run["board_project_id"],
                run["board_number"],
            )
            if await work.connection.fetchval(
                """SELECT true FROM runs WHERE board_project_id=$1 AND board_number=$2
                   AND id<>$3 AND status IN ('queued','running','waiting')
                   AND cancel_requested_at IS NULL""",
                run["board_project_id"],
                run["board_number"],
                run["id"],
            ):
                return True
            updated = await work.connection.execute(
                """UPDATE board_cards SET stage='blocked',resume_stage='working',blocked=$4,
                revision=revision+1,updated_at=now()
                WHERE project_id=$1 AND number=$2 AND revision=$3 AND stage='working' AND blocked=''""",
                run["board_project_id"],
                run["board_number"],
                run["board_revision"],
                "Bot work stopped. Check the card before requesting work again.",
            )
            if updated != "UPDATE 0":
                await touch_project(work, run["board_project_id"])
            return True
    except asyncpg.LockNotAvailableError:
        return False
