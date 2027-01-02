"""Automated review consumes the same grants, approval path and limits as assigned work."""

import json
from uuid import UUID

import asyncpg

from drover import board_runs
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import Policy
from drover.work import touch_project


async def consenting_member(
    work: TenantWork, project: UUID, account: UUID, bot: UUID, name: str
) -> UUID | None:
    if not await board_runs.hold_consent(work):
        raise Problem(409, "Board access is changing. Try again.")
    if not await board_runs.permitted(work, bot):
        return None
    try:
        member: UUID | None = await work.connection.fetchval(
            """
            SELECT m.id FROM memberships m JOIN projects p ON p.id=$1
            JOIN git_access g ON g.git_account_id=$2 AND g.bot_id=$3
            WHERE m.user_id=sys.current_user_id() AND m.role IN ('owner','admin')
            AND (cardinality(p.bot_ids)=0 OR $3=ANY(p.bot_ids))
            AND g.access IN ('read','write') AND (cardinality(g.repositories)=0 OR $4=ANY(g.repositories))
            FOR SHARE OF m,g NOWAIT""",
            project,
            account,
            bot,
            name.split("/")[-1].lower(),
        )
    except asyncpg.LockNotAvailableError as exc:
        raise Problem(409, "Board access is changing. Try again.") from exc
    return member


async def consider(
    work: TenantWork, source: asyncpg.Record, event: asyncpg.Record, policy: Policy
) -> None:
    db = work.connection
    project, bot = source["project_id"], source["review_bot"]
    if not bot or not source["review_member"]:
        return
    prior = await db.fetchrow(
        """SELECT * FROM board_events WHERE source_id=$1 AND object_key=$2
        AND review_number IS NOT NULL""",
        source["id"],
        event["object_key"],
    )
    if prior:
        if event["happened"] >= prior["happened"] and (
            event["kind"] != "open" or event["head"] != prior["head"]
        ):
            await db.execute(
                """UPDATE runs SET cancel_requested_at=now() WHERE board_review AND
            board_project_id=$1 AND board_number=$2 AND status IN ('queued','running','waiting')""",
                project,
                prior["review_number"],
            )
        return
    if (
        event["kind"] != "open"
        or not event["opened"]
        or event["opened"] < source["bound_at"]
        or event["opened"] > event["happened"]
    ):
        return
    if await db.fetchval(
        """SELECT true FROM board_events WHERE source_id=$1 AND object_key=$2
        AND id<>$3 AND kind IN ('open','closed','merged') AND happened>=$4""",
        source["id"],
        event["object_key"],
        event["id"],
        event["happened"],
    ):
        return
    if (
        await consenting_member(work, project, source["account_id"], bot, source["name"])
        != source["review_member"]
    ):
        return
    limit = _lower(
        policy.values["MaxBoardCardsPerProject"],
        json.loads(source["settings"]).get("max_board_cards_per_project"),
    )
    number = await db.fetchval(
        """UPDATE projects SET board_number=board_number+1
        WHERE id=$1 AND board_number<$2 RETURNING board_number""",
        project,
        limit,
    )
    if not number:
        return
    body = f"Repository {source['name']}\nHead {event['head']}"
    if event["card"]:
        body += f"\nUnconfirmed reference to P-{event['card']}"
    reviewer = await db.fetchval("SELECT sys.current_user_id()")
    await db.execute(
        """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title,body,stage,bot_id,
            needs_review,review_user_id,review_requested_at,review_requested_by)
        VALUES(sys.current_space(),$1,$2,$3,$4,$5,$6,'working',$7,true,$4,now(),$4)""",
        project,
        number,
        uuid7(),
        reviewer,
        f"Review pull request #{event['object_key']}",
        body,
        bot,
    )
    await db.execute("UPDATE board_events SET review_number=$2 WHERE id=$1", event["id"], number)
    await touch_project(work, project)
    await board_runs.queue(work, project, number, 1, bot, review=True)
