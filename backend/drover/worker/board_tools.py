"""Only a live board attempt may use these tools. The gate binds approval to exact arguments."""

from typing import Literal, cast
from uuid import UUID

import asyncpg
from pydantic import Field, ValidationError

from drover import board_runs
from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.governance import JsonValue
from drover.boards import Board, CardEdit, Comment, Input, NewCard
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.worker.ledger import Claim


class Report(Input):
    action: Literal["block", "review", "done"]
    text: str = Field(max_length=2000)


class Plan(Input):
    title: str = Field(max_length=200)
    body: str = Field(max_length=8000, min_length=0)
    botId: UUID | None = None


async def call_board(
    work: TenantWork,
    claim: Claim,
    policy: Policy,
    name: str,
    request: ToolCallRequest,
    call: asyncpg.Record,
) -> ToolOutcome:
    run = await claim.lock(work)
    denied = ToolOutcome({"error": "This card is no longer available."}, True)
    if not run["board_project_id"]:
        return denied
    board = Board(work, claim.space, claim.user, run["board_project_id"], policy)
    db = work.connection
    try:
        async with db.transaction():
            await db.fetchval(
                "SELECT id FROM memberships WHERE space_id=sys.current_space() AND user_id=sys.current_user_id() FOR SHARE NOWAIT"
            )
            await db.fetchval(
                "SELECT id FROM projects WHERE id=$1 FOR UPDATE NOWAIT", board.project
            )
            project = await board.lock(write=name != "board.read")
            if not await board_runs.current(work, run, policy):
                return denied
            number = run["board_number"]
            if run["board_review"] and name == "board.read":
                metadata = await db.fetchrow(
                    "SELECT title,body FROM board_cards WHERE project_id=$1 AND number=$2",
                    board.project,
                    number,
                )
                if not metadata:
                    return denied
                return ToolOutcome(
                    {"number": number, "title": metadata["title"], "body": metadata["body"]}
                )
            card = await board.detail(number)
            if name == "board.read":
                return ToolOutcome(cast(JsonValue, card.model_dump(mode="json")))
            if not request.approved or call["decided_by_user_id"] != claim.user:
                return denied
            if run["board_review"] and name != "board.report":
                return denied
            if name == "board.plan":
                plan = Plan.model_validate(request.arguments)
                if plan.botId and (
                    (project["bot_ids"] and plan.botId not in project["bot_ids"])
                    or not await db.fetchval(
                        """SELECT true FROM bot_ancestors a JOIN bots b ON b.id=a.descendant_bot_id
                        WHERE a.ancestor_bot_id=$1 AND b.id=$2 AND a.distance>0 AND b.status='active'
                        AND NOT b.is_chat_host FOR SHARE OF a,b""",
                        claim.bot,
                        plan.botId,
                    )
                ):
                    return denied
                created = await board.create(
                    NewCard(requestId=uuid7(), title=plan.title, body=plan.body)
                )
                if plan.botId:
                    await db.execute(
                        "UPDATE board_cards SET bot_id=$3 WHERE project_id=$1 AND number=$2",
                        board.project,
                        created.number,
                        plan.botId,
                    )
                return ToolOutcome({"number": created.number})
            report = Report.model_validate(request.arguments)
            fields = card.model_dump(
                exclude={
                    "number",
                    "comments",
                    "more",
                    "hasLiveRun",
                    "liveRunId",
                    "liveThreadId",
                    "assigneeUnavailable",
                    "reviewRequestedAt",
                    "reviewRequestedBy",
                    "resumeStage",
                }
            )
            if report.action == "block":
                fields.update(stage="blocked", blocked=report.text)
            elif report.action == "review":
                fields.update(needsReview=True, reviewUserId=claim.user)
                await board.comment(number, Comment(body=report.text))
            else:
                fields.update(
                    stage="complete", summary=report.text, needsReview=False, reviewUserId=None
                )
            updated = await board.edit(number, CardEdit.model_validate(fields), reporting=True)
            await db.execute("UPDATE runs SET board_reported=true WHERE id=$1", claim.run)
            return ToolOutcome({"number": number, "stage": updated.stage})
    except (ValidationError, Problem, asyncpg.LockNotAvailableError):
        return ToolOutcome({"error": "Check the card, permissions and update text."}, True)
