"""Projects desk: one tenant read, grouped queries, no private leaks."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.boards import repositories_allowed
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.policy import Policy
from drover.projects import quiet_days
from drover.work import require_boards

_CAP = 200


class DeskNeed(BaseModel):
    kind: str
    sourceId: str
    projectId: str
    projectName: str
    title: str
    action: str
    spaceId: str
    number: int | None = None
    threadId: str | None = None
    runId: str | None = None
    eventId: str | None = None


class DeskWork(BaseModel):
    projectId: str
    projectName: str
    number: int
    title: str
    stage: str


class DeskFlight(BaseModel):
    id: str
    name: str
    status: str | None
    workingCount: int
    blockedCount: int
    lastMovedAt: str
    quiet: bool


class DeskClosed(BaseModel):
    id: str
    name: str


class DeskCapture(BaseModel):
    id: str
    body: str
    source: str
    createdAt: str


class DeskView(BaseModel):
    needsYou: list[DeskNeed]
    myWork: list[DeskWork]
    inFlight: list[DeskFlight]
    closedCount: int
    closedProjects: list[DeskClosed]
    captures: list[DeskCapture]
    quietDays: int
    repositoriesAllowed: bool


_NIL = UUID(int=0)
_PRIORITY = {
    "capture": 0,
    "blocked_assigned": 1,
    "blocked_routed": 2,
    "stopped_run": 3,
    "assignee_unavailable": 4,
    "board_approval": 5,
    "chat_approval": 6,
    "needs_review": 7,
    "unconfirmed_link": 8,
}
_CARD_BOUND = frozenset(
    {
        "blocked_assigned",
        "blocked_routed",
        "stopped_run",
        "assignee_unavailable",
        "board_approval",
        "needs_review",
        "unconfirmed_link",
    }
)


async def collect_needs_you(
    work: TenantWork,
    space_id: UUID,
    user_id: UUID,
    admin: bool,
    policy: Policy,
    settings: str,
    *,
    project_id: UUID | None = None,
    captures: list[asyncpg.Record] | None = None,
) -> list[dict[str, object]]:
    db = work.connection
    repos = repositories_allowed(policy, settings)
    if captures is None:
        captures = (
            []
            if project_id
            else await db.fetch(
                """SELECT id,body,source,created_at FROM work_captures
                   WHERE filed_at IS NULL AND discarded_at IS NULL
                   ORDER BY created_at DESC,id DESC LIMIT $1""",
                _CAP,
            )
        )
    cards = await db.fetch(
        """SELECT c.project_id,c.number,c.title,c.stage,c.blocked,c.member_id,c.bot_id,
                  c.needs_review,c.review_user_id,c.assignee_unavailable,p.name AS project_name,
                  p.bot_ids,m.user_id AS member_user,
                  b.status AS bot_status,b.is_chat_host,
                  (SELECT r.principal_user_id FROM runs r WHERE r.board_project_id=c.project_id
                          AND r.board_number=c.number ORDER BY r.id DESC LIMIT 1) AS last_principal,
                  EXISTS (
                    SELECT FROM memberships mp WHERE mp.space_id=sys.current_space()
                      AND mp.user_id=(SELECT r.principal_user_id FROM runs r
                          WHERE r.board_project_id=c.project_id AND r.board_number=c.number
                          ORDER BY r.id DESC LIMIT 1)
                  ) AS principal_active
           FROM board_cards c JOIN projects p ON p.id=c.project_id
           LEFT JOIN memberships m ON m.id=c.member_id
           LEFT JOIN bots b ON b.id=c.bot_id
           WHERE p.closed_at IS NULL AND p.board_enabled IS DISTINCT FROM false
             AND c.stage NOT IN ('complete','dropped')
             AND ($1::uuid IS NULL OR c.project_id=$1)
             AND (
               c.stage='blocked' OR c.needs_review OR c.assignee_unavailable
               OR (c.member_id IS NOT NULL AND m.user_id IS NULL)
               OR (c.bot_id IS NOT NULL AND (
                    b.id IS NULL OR b.status IS DISTINCT FROM 'active' OR b.is_chat_host
                    OR (cardinality(p.bot_ids)>0 AND NOT (c.bot_id=ANY(p.bot_ids))))))""",
        project_id,
    )
    stopped = await db.fetch(
        """WITH latest AS (
               SELECT DISTINCT ON (r.board_project_id, r.board_number)
                      r.id, r.thread_id, r.board_project_id, r.board_number, r.status,
                      r.board_reported, r.principal_user_id
               FROM runs r
               WHERE r.board_number IS NOT NULL
                 AND ($1::uuid IS NULL OR r.board_project_id=$1)
               ORDER BY r.board_project_id, r.board_number, r.id DESC
           )
           SELECT r.id, th.id AS thread_id, r.board_project_id, r.board_number, r.status,
                  r.board_reported, r.principal_user_id, c.title, p.name AS project_name
           FROM latest r
           JOIN threads th ON th.id=r.thread_id
           JOIN board_cards c ON c.project_id=r.board_project_id AND c.number=r.board_number
           JOIN projects p ON p.id=r.board_project_id
           WHERE p.closed_at IS NULL AND p.board_enabled IS DISTINCT FROM false
             AND c.stage NOT IN ('complete','dropped')
             AND r.principal_user_id=$2
             AND r.status IN ('failed','cancelled','completed')
             AND NOT r.board_reported""",
        project_id,
        user_id,
    )
    approvals = await db.fetch(
        """SELECT t.id, t.tool_name, t.thread_id, t.run_id, r.principal_user_id, r.board_project_id,
                  r.board_number, th.audience_user_id, th.owner_user_id, th.project_id,
                  p.id AS bound_project, p.name AS project_name
           FROM tool_calls t
           JOIN runs r ON r.id=t.run_id
           JOIN threads th ON th.id=t.thread_id
           JOIN projects p ON p.id=coalesce(r.board_project_id, th.project_id)
           WHERE t.status='pending_approval'
             AND r.status='waiting' AND r.cancel_requested_at IS NULL
             AND p.closed_at IS NULL AND p.board_enabled IS DISTINCT FROM false
             AND ($1::uuid IS NULL OR p.id=$1)
             AND (r.board_number IS NULL OR EXISTS (
                  SELECT FROM board_cards c
                  WHERE c.project_id=r.board_project_id AND c.number=r.board_number
                    AND c.stage NOT IN ('complete','dropped')))""",
        project_id,
    )
    links = (
        await db.fetch(
            """SELECT e.id,e.card,e.source_id,b.project_id,p.name AS project_name
               FROM board_events e JOIN board_sources b ON b.id=e.source_id
               JOIN projects p ON p.id=b.project_id
               JOIN board_cards c ON c.project_id=b.project_id AND c.number=e.card
               WHERE e.kind='open' AND NOT e.confirmed AND e.card IS NOT NULL
                 AND b.automation_enabled AND e.happened>=b.bound_at
                 AND p.closed_at IS NULL AND p.board_enabled IS DISTINCT FROM false
                 AND c.stage NOT IN ('complete','dropped')
                 AND ($1::uuid IS NULL OR b.project_id=$1)
                 AND NOT EXISTS (
                      SELECT FROM board_events newer
                      WHERE newer.source_id=e.source_id AND newer.object_key=e.object_key
                        AND newer.kind IN ('open','closed','merged')
                        AND newer.id<>e.id
                        AND (newer.happened, newer.id) > (e.happened, e.id)))""",
            project_id,
        )
        if admin and repos
        else []
    )

    needs: dict[tuple[object, ...], dict[str, object]] = {}

    def offer(item: dict[str, object]) -> None:
        key = (item["kind"], item.get("eventId") or item["sourceId"], item.get("projectId"))
        current = needs.get(key)
        if current is None or _PRIORITY[str(item["kind"])] < _PRIORITY[str(current["kind"])]:
            needs[key] = item

    for capture in captures:
        offer(
            {
                "kind": "capture",
                "sourceId": str(capture["id"]),
                "projectId": str(_NIL),
                "projectName": "",
                "title": capture["body"][:80],
                "action": "File or discard",
                "spaceId": str(space_id),
            }
        )
    for card in cards:
        assigned_me = card["member_user"] == user_id
        bot_excluded = bool(
            card["bot_id"]
            and card["bot_ids"]
            and len(card["bot_ids"]) > 0
            and card["bot_id"] not in card["bot_ids"]
        )
        unavailable = (
            bool(card["assignee_unavailable"])
            or (card["member_id"] and card["member_user"] is None)
            or (
                card["bot_id"]
                and (card["bot_status"] != "active" or card["is_chat_host"] or bot_excluded)
            )
        )
        if card["stage"] == "blocked" and assigned_me:
            offer(
                {
                    "kind": "blocked_assigned",
                    "sourceId": f"{card['project_id']}:{card['number']}",
                    "projectId": str(card["project_id"]),
                    "projectName": card["project_name"],
                    "title": card["title"],
                    "action": "Unblock or reassign",
                    "spaceId": str(space_id),
                    "number": card["number"],
                }
            )
        elif card["stage"] == "blocked" and not card["member_id"]:
            principal = card["last_principal"]
            departed = principal is not None and not card["principal_active"]
            if principal == user_id or ((principal is None or departed) and admin):
                offer(
                    {
                        "kind": "blocked_routed",
                        "sourceId": f"{card['project_id']}:{card['number']}",
                        "projectId": str(card["project_id"]),
                        "projectName": card["project_name"],
                        "title": card["title"],
                        "action": "Open the item",
                        "spaceId": str(space_id),
                        "number": card["number"],
                    }
                )
        if unavailable and admin:
            offer(
                {
                    "kind": "assignee_unavailable",
                    "sourceId": f"{card['project_id']}:{card['number']}",
                    "projectId": str(card["project_id"]),
                    "projectName": card["project_name"],
                    "title": card["title"],
                    "action": "Reassign",
                    "spaceId": str(space_id),
                    "number": card["number"],
                }
            )
        if card["needs_review"] and card["review_user_id"] == user_id:
            offer(
                {
                    "kind": "needs_review",
                    "sourceId": f"{card['project_id']}:{card['number']}",
                    "projectId": str(card["project_id"]),
                    "projectName": card["project_name"],
                    "title": card["title"],
                    "action": "Accept or request changes",
                    "spaceId": str(space_id),
                    "number": card["number"],
                }
            )
    for run in stopped:
        if run["thread_id"]:
            offer(
                {
                    "kind": "stopped_run",
                    "sourceId": str(run["id"]),
                    "projectId": str(run["board_project_id"]),
                    "projectName": run["project_name"],
                    "title": run["title"],
                    "action": "Open the private run",
                    "spaceId": str(space_id),
                    "number": run["board_number"],
                    "threadId": str(run["thread_id"]),
                    "runId": str(run["id"]),
                }
            )
    for call in approvals:
        board_tool = call["tool_name"] in {
            "board.report",
            "board.plan",
            "board_report",
            "board_plan",
        }
        if board_tool and call["principal_user_id"] == user_id and call["board_project_id"]:
            offer(
                {
                    "kind": "board_approval",
                    "sourceId": str(call["id"]),
                    "projectId": str(call["board_project_id"]),
                    "projectName": call["project_name"],
                    "title": "Board update waiting",
                    "action": "Review the exact text",
                    "spaceId": str(space_id),
                    "number": call["board_number"],
                    "threadId": str(call["thread_id"]),
                    "runId": str(call["run_id"]),
                }
            )
        elif not board_tool and call["project_id"] and call["owner_user_id"] == user_id:
            offer(
                {
                    "kind": "chat_approval",
                    "sourceId": str(call["id"]),
                    "projectId": str(call["project_id"]),
                    "projectName": call["project_name"],
                    "title": "Project chat approval",
                    "action": "Open that chat",
                    "spaceId": str(space_id),
                    "threadId": str(call["thread_id"]),
                    "runId": str(call["run_id"]),
                }
            )
    for link in links:
        offer(
            {
                "kind": "unconfirmed_link",
                "sourceId": str(link["id"]),
                "eventId": str(link["id"]),
                "projectId": str(link["project_id"]),
                "projectName": link["project_name"],
                "title": f"P-{link['card']}",
                "action": "Confirm repository link",
                "spaceId": str(space_id),
                "number": link["card"],
            }
        )

    by_card: dict[tuple[str, object], dict[str, object]] = {}
    leftover: list[dict[str, object]] = []
    for item in needs.values():
        number = item.get("number")
        if number and item["kind"] in _CARD_BOUND:
            key = (str(item["projectId"]), number)
            current = by_card.get(key)
            if current is None or _PRIORITY[str(item["kind"])] < _PRIORITY[str(current["kind"])]:
                winner = dict(item)
                loser = current
            else:
                winner = current
                loser = item
            if loser is not None:
                for field in ("threadId", "runId", "eventId"):
                    if loser.get(field) and not winner.get(field):
                        winner[field] = loser[field]
            by_card[key] = winner
        else:
            leftover.append(item)
    needs_you = leftover + list(by_card.values())
    needs_you.sort(key=lambda row: (_PRIORITY[str(row["kind"])], str(row["sourceId"])))
    return needs_you


def desk_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    @router.get("/projects/desk")
    async def desk(request: Request, space_id: UUID) -> DeskView:
        identity, role = await auth.require_member(request, space_id)
        user = identity.user_id
        admin = role in {"owner", "admin"}
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            settings = await require_boards(work, policy)
            days = quiet_days(settings)
            repos = repositories_allowed(policy, settings)
            captures = await db.fetch(
                """SELECT id,body,source,created_at FROM work_captures
                   WHERE filed_at IS NULL AND discarded_at IS NULL
                   ORDER BY created_at DESC,id DESC LIMIT $1""",
                _CAP,
            )
            needs_you = await collect_needs_you(
                work, space_id, user, admin, policy, settings, captures=captures
            )
            cards = await db.fetch(
                """SELECT c.project_id,c.number,c.title,c.stage,p.name AS project_name
                   FROM board_cards c JOIN projects p ON p.id=c.project_id
                   JOIN memberships m ON m.id=c.member_id
                   WHERE p.closed_at IS NULL AND p.board_enabled IS DISTINCT FROM false
                     AND c.stage NOT IN ('complete','dropped')
                     AND m.user_id=sys.current_user_id()
                   ORDER BY p.name,c.number
                   LIMIT $1""",
                _CAP,
            )
            projects = await db.fetch(
                """SELECT p.id,p.name,p.closed_at,p.board_enabled,p.last_moved_at,
                          coalesce(counts.working,0) AS working,
                          coalesce(counts.blocked,0) AS blocked,
                          coalesce(counts.cards,0) AS cards,
                          coalesce(counts.open_cards,0) AS open_cards,
                          activity.visible_activity
                   FROM projects p
                   LEFT JOIN (
                     SELECT project_id,
                            count(*) FILTER (WHERE stage='working') AS working,
                            count(*) FILTER (WHERE stage='blocked') AS blocked,
                            count(*) AS cards,
                            count(*) FILTER (WHERE stage NOT IN ('complete','dropped')) AS open_cards
                     FROM board_cards GROUP BY project_id
                   ) counts ON counts.project_id=p.id
                   LEFT JOIN (
                     SELECT project_id, max(last_activity_at) AS visible_activity
                     FROM threads WHERE project_id IS NOT NULL GROUP BY project_id
                   ) activity ON activity.project_id=p.id
                   ORDER BY p.name,p.id"""
            )

        needs_projects = {
            UUID(str(row["projectId"]))
            for row in needs_you
            if row["kind"] != "capture" and row.get("projectId") not in {None, str(_NIL)}
        }
        my_work = [
            {
                "projectId": str(card["project_id"]),
                "projectName": card["project_name"],
                "number": card["number"],
                "title": card["title"],
                "stage": card["stage"],
            }
            for card in cards
        ]
        in_flight: list[dict[str, object]] = []
        closed: list[dict[str, object]] = []
        now = datetime.now(UTC)
        for project in projects:
            if project["closed_at"] is not None:
                closed.append({"id": str(project["id"]), "name": project["name"]})
                continue
            if project["board_enabled"] is False:
                in_flight.append(
                    {
                        "id": str(project["id"]),
                        "name": project["name"],
                        "status": None,
                        "workingCount": 0,
                        "blockedCount": 0,
                        "lastMovedAt": project["last_moved_at"].isoformat(),
                        "quiet": False,
                    }
                )
                continue
            moved = project["last_moved_at"]
            visible = project["visible_activity"]
            last = max(t for t in (moved, visible) if t is not None)
            if project["id"] in needs_projects:
                status = "needs_you"
            elif project["blocked"]:
                status = "blocked"
            elif project["working"]:
                status = "working"
            elif not project["cards"]:
                status = "no_work_yet"
            elif not project["open_cards"]:
                status = "all_complete"
            else:
                status = "planned"
            in_flight.append(
                {
                    "id": str(project["id"]),
                    "name": project["name"],
                    "status": status,
                    "workingCount": int(project["working"] or 0),
                    "blockedCount": int(project["blocked"] or 0),
                    "lastMovedAt": last.isoformat(),
                    "quiet": last < now - timedelta(days=days),
                }
            )

        return DeskView(
            needsYou=[DeskNeed.model_validate(row) for row in needs_you[:_CAP]],
            myWork=[DeskWork.model_validate(row) for row in my_work[:_CAP]],
            inFlight=[DeskFlight.model_validate(row) for row in in_flight],
            closedCount=len(closed),
            closedProjects=[DeskClosed.model_validate(row) for row in closed],
            captures=[
                DeskCapture(
                    id=str(row["id"]),
                    body=row["body"],
                    source=row["source"],
                    createdAt=row["created_at"].isoformat(),
                )
                for row in captures
            ],
            quietDays=days,
            repositoriesAllowed=repos,
        )

    return router
