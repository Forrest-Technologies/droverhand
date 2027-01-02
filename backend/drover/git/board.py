"""Apply bounded, authenticated repository facts under the project lock."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from drover import board_runs
from drover.accounts.routes import Authentication
from drover.boards import Board, Input, repositories_allowed
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.git.forge import Change, Forge
from drover.git.github_forge import GitHubForge
from drover.git.gitlab_forge import GitLabForge
from drover.git.hosts import GitHostError
from drover.git.reviews import consenting_member, consider
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import Policy
from drover.projects import require_admin
from drover.work import touch_project


class Binding(Input):
    reviewBotId: UUID | None = None
    accountId: UUID
    repository: str = Field(max_length=100, pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")
    finishMerge: bool = Field(default=False, strict=True)


class Source(BaseModel):
    reviewBotId: UUID | None
    id: UUID
    name: str
    finishMerge: bool
    automationEnabled: bool


class EnableSource(Input):
    finishMerge: bool = Field(default=False, strict=True)
    reviewBotId: UUID | None = None


class Activity(BaseModel):
    id: UUID
    sourceId: UUID
    kind: str
    key: str
    head: str
    card: int | None
    confirmed: bool
    followup: int | None
    confirmable: bool


class InstalledRepository(BaseModel):
    accountId: UUID
    name: str


class Repositories(BaseModel):
    installed: list[InstalledRepository]
    sources: list[Source]
    activity: list[Activity]


def adapters() -> dict[str, Forge]:
    hosts: dict[str, Forge] = {"github": GitHubForge()}
    if configured := GitLabForge.configured():
        hosts[configured.kind] = configured
    return hosts


async def _load(
    work: TenantWork, source: UUID, policy: Policy, hosts: Mapping[str, Forge]
) -> asyncpg.Record | None:
    row = await work.connection.fetchrow(
        """SELECT b.*,s.settings FROM board_sources b
        JOIN projects p ON p.id=b.project_id AND p.board_enabled IS DISTINCT FROM false
            AND p.closed_at IS NULL AND b.automation_enabled
        JOIN spaces s ON s.id=b.space_id
        WHERE b.id=$1 AND (b.account_id IS NULL OR EXISTS (
            SELECT FROM git_accounts a WHERE a.id=b.account_id AND a.host=b.host AND a.external_id=b.installation
            AND a.token_secret_id IS NULL AND NOT a.token_is_personal FOR SHARE))
        FOR UPDATE OF p,b""",
        source,
    )
    if (
        not row
        or not repositories_allowed(policy, row["settings"])
        or not (host := hosts.get(row["host"]))
    ):
        return None
    if host.managed:
        configured = host.managed
        if row["account_id"] or (
            row["space_id"],
            row["installation"],
            row["repository"],
            row["name"],
        ) != (configured.space, str(configured.id), configured.repository, configured.name):
            return None
    elif row["account_id"] is None:
        return None
    return row


async def _react(
    work: TenantWork, source: asyncpg.Record, event: asyncpg.Record, policy: Policy
) -> None:
    db = work.connection
    project, number = source["project_id"], event["card"]
    card = await db.fetchrow(
        "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR UPDATE", project, number
    )
    if not card or card["blocked"] or card["stage"] == "dropped":
        return
    if event["kind"] == "failed" and card["stage"] == "complete":
        if (
            event["happened"] <= card["updated_at"]
            or event["followup"]
            or not await db.fetchval(
                """SELECT true FROM board_events WHERE source_id=$1
            AND head=$2 AND card=$3 AND confirmed AND kind IN ('open','merged')""",
                source["id"],
                event["head"],
                number,
            )
        ):
            return
        limit = _lower(
            policy.values["MaxBoardCardsPerProject"],
            json.loads(source["settings"]).get("max_board_cards_per_project"),
        )
        n = await db.fetchval(
            """UPDATE projects SET board_number=board_number+1
            WHERE id=$1 AND board_number<$2 RETURNING board_number""",
            project,
            limit,
        )
        if n:
            await db.execute(
                """INSERT INTO board_cards(space_id,project_id,number,request_id,creator,title)
                VALUES(sys.current_space(),$1,$2,$3,sys.everyone(),$4)""",
                project,
                n,
                uuid7(),
                f"Investigate failed check for P-{number}",
            )
            await db.execute("UPDATE board_events SET followup=$2 WHERE id=$1", event["id"], n)
            await touch_project(work, project)
        return
    if not event["confirmed"] or event["kind"] not in {"open", "merged"}:
        return
    if await db.fetchval(
        """SELECT true FROM board_events WHERE source_id=$1 AND object_key=$2 AND id<>$3
        AND kind IN ('open','closed','merged') AND (happened, id) > ($4, $3)""",
        source["id"],
        event["object_key"],
        event["id"],
        event["happened"],
    ):
        return
    summary = card["summary"]
    if event["kind"] == "merged" and event["happened"] <= card["updated_at"]:
        return
    if event["kind"] == "open" and card["stage"] == "working":
        if card["needs_review"]:
            return
        reviewer = event["confirmed_by"] or await db.fetchval("SELECT sys.current_user_id()")
        if not reviewer:
            return
        await db.execute(
            """UPDATE board_cards SET needs_review=true,review_user_id=$3,
            review_requested_at=now(),review_requested_by=$3,revision=revision+1,updated_at=now()
            WHERE project_id=$1 AND number=$2 AND NOT needs_review""",
            project,
            number,
            reviewer,
        )
        await touch_project(work, project)
        return
    if (
        event["kind"] == "merged"
        and source["finish_merge"]
        and card["stage"] == "working"
        and card["needs_review"]
    ):
        summary = f"Merged pull request {event['object_key']} in {source['host']}/{source['name']}."
    else:
        return
    await board_runs.revoke(work, project, number)
    await db.execute(
        """UPDATE board_cards SET stage='complete',summary=$3,needs_review=false,review_user_id=NULL,
        review_requested_at=NULL,review_requested_by=NULL,revision=revision+1,updated_at=now()
        WHERE project_id=$1 AND number=$2""",
        project,
        number,
        summary,
    )
    await touch_project(work, project)


async def record(
    work: TenantWork,
    source: asyncpg.Record,
    policy: Policy,
    changes: tuple[Change, ...],
    delivery: str | None,
) -> bool:
    db = work.connection
    await db.fetchval(
        "SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text,2177))"
    )
    if delivery and await db.fetchval(
        "SELECT true FROM board_events WHERE source_id=$1 AND delivery=$2", source["id"], delivery
    ):
        return True
    limit = _lower(
        policy.values["MaxBoardEvents"], json.loads(source["settings"]).get("max_board_events")
    )
    count = await db.fetchval("SELECT count(*) FROM board_events")
    for change in sorted(changes, key=lambda c: c.at):
        if change.at < source["bound_at"] or change.at > datetime.now(UTC):
            continue
        number = None
        confirmed = False
        if change.kind in {"review", "failed", "passed"}:
            matches = await db.fetch(
                """SELECT DISTINCT card FROM board_events WHERE source_id=$1 AND head=$2
                AND confirmed AND kind IN ('open','merged') AND ($3::text IS NULL OR object_key=$3)""",
                source["id"],
                change.head,
                change.key.split("/")[0] if change.kind == "review" else None,
            )
            if len(matches) == 1:
                number = matches[0]["card"]
        else:
            prior = await db.fetchrow(
                """SELECT card,head,confirmed FROM board_events WHERE source_id=$1
                AND object_key=$2 AND kind IN ('open','closed','merged') ORDER BY happened DESC,id DESC LIMIT 1""",
                source["id"],
                change.key,
            )
            if (
                prior
                and prior["confirmed"]
                and prior["head"] == change.head
                and change.kind in {"open", "merged"}
            ):
                number, confirmed = prior["card"], True
            elif change.card:
                matches = await db.fetch(
                    """SELECT b.id FROM board_sources b JOIN board_cards c
                    ON c.project_id=b.project_id JOIN projects p ON p.id=b.project_id
                    AND p.board_enabled IS DISTINCT FROM false AND p.closed_at IS NULL
                    WHERE b.host=$1 AND b.installation=$2 AND b.repository=$3 AND c.number=$4
                    AND b.automation_enabled""",
                    source["host"],
                    source["installation"],
                    source["repository"],
                    change.card,
                )
                if len(matches) == 1 and matches[0]["id"] == source["id"]:
                    number = change.card
        row = await db.fetchrow(
            """INSERT INTO board_events(space_id,id,source_id,kind,object_key,head,happened,opened,card,confirmed,delivery)
            VALUES(sys.current_space(),$1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
            ON CONFLICT (space_id,source_id,kind,object_key,head) DO UPDATE SET
              happened=excluded.happened, card=excluded.card,confirmed=excluded.confirmed,
              id=excluded.id,delivery=excluded.delivery
            WHERE excluded.kind IN ('open','closed') AND excluded.happened>board_events.happened
            RETURNING *""",
            uuid7(),
            source["id"],
            change.kind,
            change.key,
            change.head,
            change.at,
            change.opened,
            number,
            confirmed,
            delivery,
        )
        if row:
            if count >= limit:
                count = await db.fetchval("SELECT count(*) FROM board_events")
                if count > limit:
                    return False
            else:
                count += 1
            if change.kind in {"open", "closed", "merged"}:
                await consider(work, source, row, policy)
            if number and change.kind != "open":
                await _react(work, source, row, policy)

    return True


_INVALID = (
    GitHostError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    OverflowError,
    RecursionError,
)


class Feeds:
    def __init__(self, pool: DatabasePool, policy: Policy, hosts: Mapping[str, Forge]) -> None:
        self.pool, self.policy, self.hosts = pool, policy, hosts

    async def targets(
        self,
        host: str | None = None,
        installation: str | None = None,
        repository: str | None = None,
    ) -> list[asyncpg.Record]:
        if not self.policy.enabled("AllowGitHostEvents") or not self.policy.enabled(
            "AllowProjectBoards"
        ):
            return []
        async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
            rows = await work.connection.fetch(
                "SELECT * FROM sys.board_sources_due($1,$2,$3)", host, installation, repository
            )
            await work.commit()
            return rows

    async def scope(self, target: asyncpg.Record) -> TenantScope:
        space = target["space_id"]
        async with TenantScope(self.pool.raw_pool, TenantContext(space)).begin() as work:
            user = await work.connection.fetchval(
                """SELECT m.user_id FROM board_sources b JOIN memberships m
                ON m.id=b.review_member AND m.role IN ('owner','admin') WHERE b.id=$1""",
                target["source_id"],
            )
        return TenantScope(self.pool.raw_pool, TenantContext(space, user))

    async def poll(self) -> None:
        for target in await self.targets():
            scope = await self.scope(target)
            async with scope.begin() as work:
                source = await _load(work, target["source_id"], self.policy, self.hosts)
            if not source or not (adapter := self.hosts.get(source["host"])):
                continue
            try:
                page = await adapter.poll(
                    source["installation"], source["name"], source["repository"], source["cursor"]
                )
            except _INVALID:
                continue
            async with scope.begin() as work:
                fresh = await _load(work, target["source_id"], self.policy, self.hosts)
                if (
                    fresh
                    and fresh["cursor"] == source["cursor"]
                    and fresh["bound_at"] == source["bound_at"]
                ):
                    if not await record(work, fresh, self.policy, page.changes, None):
                        continue
                    await work.connection.execute(
                        "UPDATE board_sources SET cursor=$2 WHERE id=$1", source["id"], page.cursor
                    )
                    await work.commit()

    async def deliver(self, host: str, headers: Mapping[str, str], body: bytes) -> None:
        try:
            event = self.hosts[host].verify(headers, body)
        except _INVALID:
            raise Problem(404) from None
        for target in await self.targets(host, event.installation, event.repository):
            scope = await self.scope(target)
            async with scope.begin() as work:
                source = await _load(work, target["source_id"], self.policy, self.hosts)
                if (
                    source
                    and source["name"].lower() == event.name.lower()
                    and (source["host"], source["installation"], source["repository"])
                    == (
                        host,
                        event.installation,
                        event.repository,
                    )
                ):
                    if await record(work, source, self.policy, event.changes, event.identity):
                        await work.commit()
                    else:
                        raise Problem(409)


def routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy,
    hosts: Mapping[str, Forge] | None = None,
) -> APIRouter:
    router = APIRouter()
    enabled = policy.enabled("AllowProjectBoards") and policy.enabled("AllowGitHostEvents")
    feeds = Feeds(pool, policy, (adapters() if hosts is None else hosts) if enabled else {})
    root = "/api/spaces/{space_id:uuid}/projects/{project_id:uuid}/board/repositories"

    async def lock(work: TenantWork, space: UUID, user: UUID, project: UUID, admin: bool) -> str:
        if admin:
            await require_admin(work, space, user)
        row = await Board(work, space, user, project, policy).lock(write=True)
        if not repositories_allowed(policy, row["space_settings"]):
            raise Problem(404)
        return str(row["space_settings"])

    @router.post("/api/forge/{host}", status_code=204)
    async def receive(request: Request, host: str) -> Response:
        if not enabled:
            raise Problem(404)
        await feeds.deliver(host, request.headers, await request.body())
        return Response(status_code=204)

    @router.get(root)
    async def read(
        request: Request, space_id: UUID, project_id: UUID, eventId: UUID | None = None
    ) -> Repositories:
        identity, role = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            await lock(work, space_id, identity.user_id, project_id, False)
            sources = await work.connection.fetch(
                """SELECT id,host||'/'||name AS name,review_bot AS "reviewBotId",finish_merge AS "finishMerge",
                       automation_enabled AS "automationEnabled" FROM board_sources
                WHERE project_id=$1 ORDER BY name,id""",
                project_id,
            )
            events = await work.connection.fetch(
                """SELECT e.id,e.source_id AS "sourceId",kind,object_key AS key,head,card,confirmed,followup,
                       (b.automation_enabled AND e.kind='open' AND e.card IS NOT NULL AND NOT e.confirmed
                        AND e.happened>=b.bound_at
                        AND NOT EXISTS (
                             SELECT FROM board_events newer
                             WHERE newer.source_id=e.source_id AND newer.object_key=e.object_key
                               AND newer.kind IN ('open','closed','merged') AND newer.id<>e.id
                               AND (newer.happened, newer.id) > (e.happened, e.id))) AS confirmable
                FROM board_events e JOIN board_sources b ON b.id=e.source_id WHERE b.project_id=$1
                ORDER BY happened DESC,e.id DESC LIMIT 100""",
                project_id,
            )
            if eventId and all(row["id"] != eventId for row in events):
                extra = await work.connection.fetchrow(
                    """SELECT e.id,e.source_id AS "sourceId",kind,object_key AS key,head,card,confirmed,followup,
                           (b.automation_enabled AND e.kind='open' AND e.card IS NOT NULL AND NOT e.confirmed
                            AND e.happened>=b.bound_at
                            AND NOT EXISTS (
                                 SELECT FROM board_events newer
                                 WHERE newer.source_id=e.source_id AND newer.object_key=e.object_key
                                   AND newer.kind IN ('open','closed','merged') AND newer.id<>e.id
                                   AND (newer.happened, newer.id) > (e.happened, e.id))) AS confirmable
                    FROM board_events e JOIN board_sources b ON b.id=e.source_id
                    WHERE b.project_id=$1 AND e.id=$2""",
                    project_id,
                    eventId,
                )
                if extra:
                    events = [*events, extra]
            return Repositories(
                installed=[
                    InstalledRepository(
                        accountId=host.managed.id, name=host.kind + "/" + host.managed.name
                    )
                    for host in feeds.hosts.values()
                    if host.managed
                    and host.managed.space == space_id
                    and role in {"owner", "admin"}
                ],
                sources=[Source(**dict(r)) for r in sources],
                activity=[Activity(**dict(r)) for r in events],
            )

    @router.post(root)
    async def bind(request: Request, space_id: UUID, project_id: UUID, body: Binding) -> Source:
        identity, _ = await auth.require_member(request, space_id)
        scope = TenantScope(pool.raw_pool, TenantContext(space_id, identity.user_id))
        account_sql = """SELECT host,external_id,login FROM git_accounts WHERE id=$1 AND token_secret_id IS NULL
            AND NOT token_is_personal FOR SHARE"""
        async with scope.begin() as work:
            await lock(work, space_id, identity.user_id, project_id, True)
            account = await work.connection.fetchrow(account_sql, body.accountId)
        if account:
            host, installation = account["host"], account["external_id"]
            name = account["login"] + "/" + body.repository.lower()
            adapter = feeds.hosts.get(host)
            if not adapter or adapter.managed:
                raise Problem(404)
        else:
            adapter = next(
                (
                    a
                    for a in feeds.hosts.values()
                    if a.managed and a.managed.space == space_id and a.managed.id == body.accountId
                ),
                None,
            )
            if (
                not adapter
                or not adapter.managed
                or body.reviewBotId
                or body.repository != adapter.managed.name.split("/")[-1]
            ):
                raise Problem(404)
            host, installation, name = adapter.kind, str(adapter.managed.id), adapter.managed.name
        try:
            repo = await adapter.resolve(installation, name)
        except _INVALID:
            raise Problem(409, "The installation cannot read this repository.") from None
        async with scope.begin() as work:
            await work.connection.fetchval(
                "SELECT id FROM spaces WHERE id=sys.current_space() FOR SHARE"
            )
            settings = await lock(work, space_id, identity.user_id, project_id, True)
            db = work.connection
            if await db.fetchrow(account_sql, body.accountId) != account:
                raise Problem(409)
            await db.fetchval(
                "SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text,2177))"
            )
            if await db.fetchval("SELECT count(*) FROM board_sources") >= _lower(
                policy.values["MaxBoardRepositories"],
                json.loads(settings).get("max_board_repositories"),
            ):
                raise Problem(409, "This space has reached its repository limit.")
            member = None
            if body.reviewBotId:
                member = await consenting_member(
                    work, project_id, body.accountId, body.reviewBotId, name
                )
                if not member:
                    raise Problem(
                        409,
                        "Choose a project bot with Git read access and permission to read and report on cards.",
                    )
            source = await db.fetchval(
                """INSERT INTO board_sources(space_id,id,project_id,account_id,host,installation,repository,name,finish_merge,review_member,review_bot,automation_enabled)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,true) ON CONFLICT DO NOTHING RETURNING id""",
                space_id,
                uuid7(),
                project_id,
                body.accountId if account else None,
                host,
                installation,
                repo,
                name,
                body.finishMerge,
                member,
                body.reviewBotId,
            )
            if not source:
                raise Problem(409, "This repository is already connected.")
            await audit(work, project_id, "board.connected", source)
            await work.commit()
            return Source(
                id=source,
                name=host + "/" + name,
                finishMerge=body.finishMerge,
                reviewBotId=body.reviewBotId,
                automationEnabled=True,
            )

    @router.post(root + "/{source_id:uuid}/enable")
    async def enable(
        request: Request, space_id: UUID, project_id: UUID, source_id: UUID, body: EnableSource
    ) -> Source:
        identity, _ = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            await lock(work, space_id, identity.user_id, project_id, True)
            db = work.connection
            source = await db.fetchrow(
                "SELECT * FROM board_sources WHERE id=$1 AND project_id=$2 FOR UPDATE",
                source_id,
                project_id,
            )
            if not source:
                raise Problem(404)
            if source["automation_enabled"]:
                raise Problem(409, "This repository is already active.")
            if source["account_id"]:
                account = await db.fetchrow(
                    """SELECT host,external_id FROM git_accounts WHERE id=$1 AND token_secret_id IS NULL
                       AND NOT token_is_personal FOR SHARE""",
                    source["account_id"],
                )
                if (
                    not account
                    or account["host"] != source["host"]
                    or account["external_id"] != source["installation"]
                ):
                    raise Problem(404)
            else:
                adapter = next(
                    (
                        host
                        for host in feeds.hosts.values()
                        if host.managed
                        and host.managed.space == space_id
                        and str(host.managed.id) == source["installation"]
                    ),
                    None,
                )
                if not adapter or not adapter.managed or body.reviewBotId:
                    raise Problem(404)
                if (
                    source["space_id"],
                    source["installation"],
                    source["repository"],
                    source["name"],
                ) != (
                    adapter.managed.space,
                    str(adapter.managed.id),
                    adapter.managed.repository,
                    adapter.managed.name,
                ):
                    raise Problem(404)
            member = None
            review_bot = body.reviewBotId
            if review_bot:
                member = await consenting_member(
                    work, project_id, source["account_id"], review_bot, source["name"]
                )
                if not member:
                    raise Problem(
                        409,
                        "Choose a project bot with Git read access and permission to read and report on cards.",
                    )
            row = await db.fetchrow(
                """UPDATE board_sources SET automation_enabled=true,bound_at=now(),cursor=1,
                       finish_merge=$3,review_bot=$4,review_member=$5
                   WHERE id=$1 AND project_id=$2
                   RETURNING id,host||'/'||name AS name,review_bot AS "reviewBotId",
                             finish_merge AS "finishMerge",automation_enabled AS "automationEnabled" """,
                source_id,
                project_id,
                body.finishMerge,
                review_bot,
                member,
            )
            if not row:
                raise Problem(404)
            await audit(work, project_id, "board.automation_enabled", source_id)
            await work.commit()
            return Source(**dict(row))

    @router.delete(root + "/{source_id:uuid}", status_code=204)
    async def remove(
        request: Request, space_id: UUID, project_id: UUID, source_id: UUID
    ) -> Response:
        identity, _ = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            await lock(work, space_id, identity.user_id, project_id, True)
            if not await work.connection.fetchval(
                "DELETE FROM board_sources WHERE id=$1 AND project_id=$2 RETURNING true",
                source_id,
                project_id,
            ):
                raise Problem(404)
            await audit(work, project_id, "board.disconnected", source_id)
            await work.commit()
        return Response(status_code=204)

    @router.post(root + "/{source_id:uuid}/confirm/{event_id:uuid}", status_code=204)
    async def confirm(
        request: Request, space_id: UUID, project_id: UUID, source_id: UUID, event_id: UUID
    ) -> Response:
        identity, _ = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            await lock(work, space_id, identity.user_id, project_id, False)
            source = await _load(work, source_id, policy, feeds.hosts)
            if not source or source["project_id"] != project_id:
                raise Problem(404)
            row = await work.connection.fetchrow(
                """UPDATE board_events SET confirmed=true,confirmed_by=sys.current_user_id() WHERE source_id=$1
                AND id=$2 AND kind='open' AND card IS NOT NULL AND NOT confirmed AND happened>=$3
                AND NOT EXISTS (SELECT FROM board_events newer WHERE newer.source_id=$1
                    AND newer.kind IN ('open','closed','merged') AND newer.object_key=board_events.object_key
                    AND newer.id<>$2
                    AND (newer.happened, newer.id) > (board_events.happened, board_events.id))
                RETURNING *""",
                source_id,
                event_id,
                source["bound_at"],
            )
            if not row:
                raise Problem(409)
            linked = await work.connection.fetch(
                """UPDATE board_events SET card=$3 WHERE source_id=$1 AND head=$2
                AND (kind IN ('failed','passed') OR (kind='review' AND split_part(object_key,'/',1)=$5)) AND card IS NULL AND happened>=$4
                AND NOT EXISTS (SELECT FROM board_events links WHERE links.source_id=$1 AND links.head=$2
                    AND links.confirmed AND links.card<>$3) RETURNING *""",
                source_id,
                row["head"],
                row["card"],
                source["bound_at"],
                row["object_key"],
            )
            for item in linked:
                await _react(work, source, item, policy)
            await _react(work, source, row, policy)
            await audit(work, project_id, "board.confirmed", event_id)
            await work.commit()
        return Response(status_code=204)

    return router


async def audit(work: TenantWork, project: UUID, action: str, item: UUID) -> None:
    await work.connection.execute(
        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,sys.current_space(),'user',sys.current_user_id(),$2,'project',$3,$4)""",
        uuid7(),
        action,
        project,
        json.dumps({"id": str(item)}),
    )
