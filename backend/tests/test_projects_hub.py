"""Stage 1A desk, captures, close, and shared movement."""

import asyncio
import itertools
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents import AgentEvent
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy

BOARDS = Policy.resolve(overrides={"AllowProjectBoards": "true"})
OFF = Policy.resolve(overrides={"AllowProjectBoards": "false"})


async def _owner(app_pool: DatabasePool, policy: Policy) -> tuple[httpx.AsyncClient, str, UUID]:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=policy)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    )
    await client.__aenter__()
    space = (await client.get("/api/session")).json()["spaces"][0]["id"]
    return client, space, owner.user_id


@pytest.mark.asyncio
async def test_desk_and_captures_fail_closed_when_boards_are_off(app_pool: DatabasePool) -> None:
    client, space, _ = await _owner(app_pool, OFF)
    try:
        desk = await client.get(f"/api/spaces/{space}/projects/desk")
        assert desk.status_code == 404
        assert desk.json()["code"] == "boards_disabled"
        captures = await client.get(f"/api/spaces/{space}/captures")
        assert captures.status_code == 404
        assert captures.json()["code"] == "boards_disabled"
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["backlog", "ready", "review", "done"])
async def test_legacy_stage_asks_the_client_to_update(app_pool: DatabasePool, stage: str) -> None:
    client, space, _ = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        refused = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/1",
            json={
                **card,
                "stage": stage,
            },
        )
        assert refused.status_code == 400
        assert "Planned, Working, Blocked, and Complete" in refused.json()["title"]
        anonymous = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/1",
            json={**card, "stage": stage},
            headers={"authorization": "Bearer invalid"},
        )
        assert anonymous.status_code == 401
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_capture_stays_private_until_filed(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                uuid4(),
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        capture = (
            (
                await client.post(
                    f"/api/spaces/{space}/captures",
                    json={"requestId": str(uuid4()), "body": "Remember the launch notes"},
                )
            )
            .raise_for_status()
            .json()
        )
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        assert (
            await client.get(f"/api/spaces/{space}/captures", headers=member_headers)
        ).json() == []
        filed = (
            (
                await client.post(
                    f"/api/spaces/{space}/captures/{capture['id']}/file",
                    json={
                        "requestId": str(uuid4()),
                        "projectId": project,
                        "title": "Launch notes",
                        "body": "Remember the launch notes",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert filed["filedProjectId"] == project
        card = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        assert card["stage"] == "planned"
        assert "source" not in card and "sourceRef" not in card
        assert (
            await client.delete(f"/api/spaces/{space}/projects/{project}?includeBoard=true")
        ).status_code == 204
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            left = await work.connection.fetchval(
                "SELECT filed_number FROM work_captures WHERE id=$1", UUID(capture["id"])
            )
            assert left == 1


@pytest.mark.asyncio
async def test_close_freezes_writes_and_private_chat_does_not_move_project(
    app_pool: DatabasePool,
) -> None:
    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            before = await work.connection.fetchval(
                "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
            )
        bot = uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            model = uuid4()
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                user,
            )
            await work.commit()
        from drover.threads.service import Threads

        await Threads(app_pool, UUID(space), user).create(
            bot, main=False, title="Private notes", project=UUID(project)
        )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            after = await work.connection.fetchval(
                "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
            )
        assert after == before
        preview = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/close-preview"))
            .raise_for_status()
            .json()
        )
        assert preview["openCards"] == 0
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/close", json={"cancelRuns": False}
            )
        ).raise_for_status()
        assert (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards",
                json={"title": "Nope", "requestId": str(uuid4())},
            )
        ).status_code == 409
        (await client.post(f"/api/spaces/{space}/projects/{project}/reopen")).raise_for_status()
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards",
                json={"title": "Plan", "requestId": str(uuid4())},
            )
        ).raise_for_status()
        desk = (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        assert any(row["name"] == "Hub" for row in desk["inFlight"])
    finally:
        await client.aclose()


def _edit(card: dict[str, object], **changes: object) -> dict[str, object]:
    skip = {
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
    return {k: v for k, v in card.items() if k not in skip} | changes


@pytest.mark.asyncio
async def test_planning_routes_fail_closed_for_each_boards_switch(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    headers = {"authorization": "Bearer " + tickets.issue("access", owner)}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=BOARDS)),
        base_url="https://localhost",
        headers=headers,
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        paths = [
            ("GET", f"/api/spaces/{space}/projects/settings"),
            ("PUT", f"/api/spaces/{space}/projects/settings"),
            ("GET", f"/api/spaces/{space}/projects/{project}/close-preview"),
            ("POST", f"/api/spaces/{space}/projects/{project}/close"),
            ("POST", f"/api/spaces/{space}/projects/{project}/reopen"),
            ("GET", f"/api/spaces/{space}/projects/desk"),
            ("GET", f"/api/spaces/{space}/captures"),
            ("POST", f"/api/spaces/{space}/threads/{uuid4()}/file-work"),
        ]

        async def refused(http: httpx.AsyncClient) -> None:
            for method, path in paths:
                payload: dict[str, object] | None
                if method == "GET":
                    payload = None
                elif path.endswith("/settings"):
                    payload = {"projectQuietDays": 7}
                elif path.endswith("/file-work"):
                    payload = {"requestId": str(uuid4()), "body": "Note"}
                else:
                    payload = {"cancelRuns": False}
                response = await http.request(method, path, json=payload)
                assert response.status_code == 404, path
                assert response.json()["code"] == "boards_disabled"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=OFF)),
            base_url="https://localhost",
            headers=headers,
        ) as denied:
            await refused(denied)

        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE spaces SET settings=settings || '{"allow_project_boards":false}'::jsonb
                   WHERE id=sys.current_space()"""
            )
            await work.commit()
        await refused(client)
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE spaces SET settings=settings || '{"allow_project_boards":true}'::jsonb
                   WHERE id=sys.current_space()"""
            )
            await work.connection.execute(
                "UPDATE projects SET board_enabled=false WHERE id=$1", UUID(project)
            )
            await work.commit()
        for method, path in paths[2:5]:
            payload = (
                {"cancelRuns": False} if method == "POST" and path.endswith("/close") else None
            )
            response = await client.request(method, path, json=payload)
            assert response.status_code == 404, path
        await client.aclose()


@pytest.mark.asyncio
async def test_chat_filing_keeps_private_provenance(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                uuid4(),
                UUID(space),
                member.user_id,
            )
            model, bot = uuid4(), uuid4()
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                owner.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        thread = (
            (
                await client.post(
                    f"/api/spaces/{space}/bots/{bot}/threads",
                    json={"title": "Secret launch", "projectId": project},
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        missing = await client.post(
            f"/api/spaces/{space}/threads/{uuid4()}/file-work",
            json={
                "requestId": str(uuid4()),
                "body": "Note",
                "projectId": project,
                "title": "Shared",
            },
        )
        assert missing.status_code == 404
        blank = await client.post(
            f"/api/spaces/{space}/threads/{thread}/file-work",
            json={"requestId": str(uuid4()), "body": "Note", "projectId": project, "title": "  "},
        )
        assert blank.status_code == 400
        request_id = str(uuid4())
        filed = (
            (
                await client.post(
                    f"/api/spaces/{space}/threads/{thread}/file-work",
                    json={
                        "requestId": request_id,
                        "body": "Ship notes",
                        "projectId": project,
                        "title": "Launch notes",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        replay = (
            (
                await client.post(
                    f"/api/spaces/{space}/threads/{thread}/file-work",
                    json={
                        "requestId": request_id,
                        "body": "Ship notes",
                        "projectId": project,
                        "title": "Launch notes",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert replay["card"]["number"] == filed["card"]["number"]
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            moved = await work.connection.fetchval(
                "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
            )
            captures = await work.connection.fetch("SELECT * FROM work_captures")
            assert len(captures) == 1
            assert captures[0]["source"] == "chat"
            assert captures[0]["source_ref"] == UUID(thread)
        replay_again = (
            await client.post(
                f"/api/spaces/{space}/threads/{thread}/file-work",
                json={
                    "requestId": request_id,
                    "body": "Ship notes",
                    "projectId": project,
                    "title": "Launch notes",
                },
            )
        ).raise_for_status()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            assert (
                await work.connection.fetchval(
                    "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
                )
                == moved
            )
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        card = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    headers=member_headers,
                )
            )
            .raise_for_status()
            .json()
        )
        assert card["title"] == "Launch notes"
        assert "Secret launch" not in str(card)
        assert thread not in str(card)
        assert (
            await client.get(f"/api/spaces/{space}/captures", headers=member_headers)
        ).json() == []
        assert replay_again.json()["card"]["title"] == "Launch notes"


@pytest.mark.asyncio
async def test_review_prerequisites_and_history_comments(app_pool: DatabasePool) -> None:
    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        first = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Parent", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        child = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Child", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        planned_review = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/1",
            json=_edit(first, needsReview=True, reviewUserId=str(user)),
        )
        assert planned_review.status_code == 400
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(first, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        reviewed = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, needsReview=True, reviewUserId=str(user)),
                )
            )
            .raise_for_status()
            .json()
        )
        cleared = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/1",
            json=_edit(reviewed, needsReview=False, reviewUserId=None),
        )
        assert cleared.status_code == 403
        blocked = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/2",
            json=_edit(child, stage="blocked", blocked="Wait", parents=[1]),
        )
        assert blocked.status_code == 409
        working_child = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/2",
                    json=_edit(child, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        blocked_child = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/2",
                    json=_edit(working_child, stage="blocked", blocked="Hold"),
                )
            )
            .raise_for_status()
            .json()
        )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO board_links(space_id,project_id,child,parent)
                   VALUES(sys.current_space(),$1,2,1)""",
                UUID(project),
            )
            await work.connection.execute(
                "UPDATE board_cards SET resume_stage='working' WHERE project_id=$1 AND number=2",
                UUID(project),
            )
            revision = await work.connection.fetchval(
                "SELECT revision FROM board_cards WHERE project_id=$1 AND number=2",
                UUID(project),
            )
            await work.commit()
        refused = await client.post(
            f"/api/spaces/{space}/projects/{project}/board/cards/2/unblock",
            json={"revision": revision},
        )
        assert refused.status_code == 409
        assert blocked_child["stage"] == "blocked"
        done = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(reviewed, stage="complete", summary="Reviewed"),
                )
            )
            .raise_for_status()
            .json()
        )
        assert (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards/1/comments",
                json={"body": "Too late"},
            )
        ).status_code == 409
        assert done["stage"] == "complete"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_disable_close_and_reopen_keep_automation_off(app_pool: DatabasePool) -> None:
    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards",
                json={"title": "Plan", "requestId": str(uuid4())},
            )
        ).raise_for_status()
        source = uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO board_sources(space_id,id,project_id,host,installation,repository,name,finish_merge,automation_enabled)
                   VALUES(sys.current_space(),$1,$2,'github','1','1','sample/repo',true,true)""",
                source,
                UUID(project),
            )
            await work.commit()
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board", json={"enabled": False}
            )
        ).raise_for_status()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            row = await work.connection.fetchrow("SELECT * FROM board_sources WHERE id=$1", source)
            assert row is not None
            assert row["automation_enabled"] is False
            assert row["finish_merge"] is False
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board", json={"enabled": True}
            )
        ).raise_for_status()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            assert (
                await work.connection.fetchval(
                    "SELECT automation_enabled FROM board_sources WHERE id=$1", source
                )
                is False
            )
            bound = await work.connection.fetchval(
                "SELECT bound_at FROM board_sources WHERE id=$1", source
            )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/close", json={"cancelRuns": False}
            )
        ).raise_for_status()
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/close", json={"cancelRuns": False}
            )
        ).raise_for_status()
        (await client.post(f"/api/spaces/{space}/projects/{project}/reopen")).raise_for_status()
        (await client.post(f"/api/spaces/{space}/projects/{project}/reopen")).raise_for_status()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            row = await work.connection.fetchrow("SELECT * FROM board_sources WHERE id=$1", source)
            assert row is not None
            assert row["automation_enabled"] is False
            assert row["bound_at"] == bound
            assert (
                await work.connection.fetchval(
                    "SELECT closed_at FROM projects WHERE id=$1", UUID(project)
                )
                is None
            )
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_departed_assignee_is_marked_and_listed(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Assigned", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board/cards/1",
                json=_edit(card, memberId=str(membership)),
            )
        ).raise_for_status()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute("DELETE FROM memberships WHERE id=$1", membership)
            flagged = await work.connection.fetchval(
                "SELECT assignee_unavailable FROM board_cards WHERE project_id=$1 AND number=1",
                UUID(project),
            )
            await work.commit()
        assert flagged is True
        board = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board"))
            .raise_for_status()
            .json()
        )
        assert board["cards"][0]["assigneeUnavailable"] is True
        desk = (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        assert any(row["kind"] == "assignee_unavailable" for row in desk["needsYou"])


@pytest.mark.asyncio
async def test_revocation_lock_covers_concurrent_dispatch(app_pool: DatabasePool) -> None:
    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards",
                json={"title": "Plan", "requestId": str(uuid4())},
            )
        ).raise_for_status()
        started = asyncio.Event()
        release = asyncio.Event()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            model, bot = uuid4(), uuid4()
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                user,
            )
            await work.commit()

        async def hold() -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as work:
                await work.connection.fetchval(
                    "SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, 2176))"
                )
                started.set()
                await release.wait()
                await work.commit()

        async def revoke() -> str:
            await started.wait()
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as work:
                await work.connection.execute(
                    "UPDATE bots SET instructions='Changed' WHERE space_id=sys.current_space()"
                )
                await work.commit()
            return "revoked"

        holder = asyncio.create_task(hold())
        waiter = asyncio.create_task(revoke())
        await started.wait()
        await asyncio.sleep(0.05)
        assert not waiter.done()
        release.set()
        assert await waiter == "revoked"
        await holder
    finally:
        await client.aclose()


_RUN_SEQ = itertools.count(1)


def _ordered_run_id() -> UUID:
    ms = 0x019000000000 + next(_RUN_SEQ)
    return UUID(int=(ms << 80) | (7 << 76) | (2 << 62))


async def _seed_board_run(
    app_pool: DatabasePool,
    space: str,
    user: UUID,
    project: str,
    revision: int,
    *,
    principal: UUID | None = None,
    audience: UUID | None = None,
    status: str = "failed",
    run_id: UUID | None = None,
) -> tuple[UUID, UUID, UUID]:
    model, bot, thread = uuid4(), uuid4(), uuid4()
    run = run_id or _ordered_run_id()
    owner = principal or user
    visible = audience or owner
    async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
        await work.connection.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
               VALUES($1,$2,'Sample','openai','none','space','ready')""",
            model,
            UUID(space),
        )
        await work.connection.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
               VALUES($1,$2,'Writer',$5,'','',$3,'model','private','{}','active',0,$4)""",
            bot,
            UUID(space),
            model,
            user,
            "writer-" + bot.hex[:12],
        )
        await work.commit()
    async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), visible)).begin() as work:
        await work.connection.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,project_id)
               VALUES($1,$2,$3,$4,$3,'Card P-1','chat',$5)""",
            thread,
            UUID(space),
            visible,
            bot,
            UUID(project),
        )
        await work.connection.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
               depth,status,tainted,attempt,last_event_seq,requires_call_approval,board_project_id,
               board_number,board_revision,board_retry,board_review)
               VALUES($1,$2,$3,$4,$5,'message',$1,0,$6,true,0,1,true,$7,1,$8,0,false)""",
            run,
            UUID(space),
            thread,
            bot,
            owner,
            status,
            UUID(project),
            revision,
        )
        await work.commit()
    return run, thread, bot


@pytest.mark.asyncio
async def test_settlement_does_not_deadlock_with_edit_or_close(app_pool: DatabasePool) -> None:
    from drover.board_runs import stopped
    from drover.boards import Board
    from drover.worker.ledger import Claim, notify, roll_up_usage

    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        run_id, thread, bot = await _seed_board_run(
            app_pool, space, user, project, int(working["revision"])
        )

        async def settle(nowait_failed: asyncio.Event) -> None:
            claim = Claim(run_id, UUID(space), user, "", 0, thread, bot, user)
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as worker:
                row = await worker.connection.fetchrow("SELECT * FROM runs WHERE id=$1", run_id)
                assert row is not None
                settled = await stopped(worker, row)
                await roll_up_usage(worker, claim)
                await notify(worker, claim, "run.finished")
                await worker.commit()
            if not settled:
                nowait_failed.set()
                async with TenantScope(
                    app_pool.raw_pool, TenantContext(UUID(space), user)
                ).begin() as follow:
                    fresh = await follow.connection.fetchrow(
                        "SELECT * FROM runs WHERE id=$1", run_id
                    )
                    assert fresh is not None
                    assert await stopped(follow, fresh, nowait=False) is True
                    await follow.commit()

        locked = asyncio.Event()
        release = asyncio.Event()

        async def hold_edit() -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as edit:
                board = Board(edit, UUID(space), user, UUID(project), BOARDS)
                await board.lock(write=True)
                await edit.connection.fetchrow(
                    "SELECT * FROM board_cards WHERE project_id=$1 AND number=$2 FOR NO KEY UPDATE",
                    UUID(project),
                    1,
                )
                locked.set()
                await release.wait()
                await edit.commit()

        holder = asyncio.create_task(hold_edit())
        await locked.wait()
        nowait_failed = asyncio.Event()
        settler = asyncio.create_task(settle(nowait_failed))
        finished = False
        try:
            await asyncio.wait_for(nowait_failed.wait(), timeout=5)
            finished = True
        finally:
            release.set()
            await holder
            if not finished and not settler.done():
                settler.cancel()
                await asyncio.gather(settler, return_exceptions=True)
        await settler
        blocked = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        assert blocked["stage"] == "blocked"
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards/1/unblock",
                json={"revision": blocked["revision"]},
            )
        ).raise_for_status()
        working = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        if working["stage"] != "working":
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, stage="working"),
                )
            ).raise_for_status()
            working = (
                (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
                .raise_for_status()
                .json()
            )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                "UPDATE runs SET board_revision=$2,board_reported=false,status='failed' WHERE id=$1",
                run_id,
                working["revision"],
            )
            await work.commit()
        locked = asyncio.Event()
        release = asyncio.Event()
        retry = asyncio.Event()

        async def settle_after_edit() -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as worker:
                row = await worker.connection.fetchrow("SELECT * FROM runs WHERE id=$1", run_id)
                assert row is not None
                settled = await stopped(worker, row)
                await worker.commit()
            assert settled is False
            nowait_failed.set()
            await retry.wait()
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as follow:
                fresh = await follow.connection.fetchrow("SELECT * FROM runs WHERE id=$1", run_id)
                assert fresh is not None
                assert await stopped(follow, fresh, nowait=False) is True
                await follow.commit()

        holder = asyncio.create_task(hold_edit())
        await locked.wait()
        nowait_failed = asyncio.Event()
        settler = asyncio.create_task(settle_after_edit())
        finished = False
        try:
            await asyncio.wait_for(nowait_failed.wait(), timeout=5)
            finished = True
        finally:
            release.set()
            await holder
            if not finished and not settler.done():
                settler.cancel()
                await asyncio.gather(settler, return_exceptions=True)
        edited = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, title="Plan held"),
                )
            )
            .raise_for_status()
            .json()
        )
        retry.set()
        await settler
        current = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        assert current["title"] == "Plan held"
        assert current["revision"] == edited["revision"]
        assert current["stage"] == "working"

        working = current
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """UPDATE runs SET board_revision=$2,board_reported=false,status='queued',
                   cancel_requested_at=NULL WHERE id=$1""",
                run_id,
                working["revision"],
            )
            await work.commit()
        locked = asyncio.Event()
        release = asyncio.Event()
        holder = asyncio.create_task(hold_edit())
        await locked.wait()
        cancel = asyncio.create_task(client.post(f"/api/spaces/{space}/runs/{run_id}/cancel"))
        finished = False
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 2.0
            while loop.time() < deadline:
                async with TenantScope(
                    app_pool.raw_pool, TenantContext(UUID(space), user)
                ).begin() as work:
                    if await work.connection.fetchval(
                        "SELECT cancel_requested_at IS NOT NULL FROM runs WHERE id=$1", run_id
                    ):
                        break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("cancel_requested_at was not set while project was locked")
            assert not cancel.done()
            finished = True
        finally:
            release.set()
            await holder
            if not finished and not cancel.done():
                cancel.cancel()
                await asyncio.gather(cancel, return_exceptions=True)
        (await asyncio.wait_for(cancel, timeout=5)).raise_for_status()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            stage = await work.connection.fetchval(
                "SELECT stage FROM board_cards WHERE project_id=$1 AND number=1", UUID(project)
            )
            cancelled = await work.connection.fetchval(
                "SELECT cancel_requested_at IS NOT NULL FROM runs WHERE id=$1", run_id
            )
        assert cancelled
        assert stage == "blocked"
        blocked = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards/1/unblock",
                json={"revision": blocked["revision"]},
            )
        ).raise_for_status()
        working = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                "UPDATE runs SET board_revision=$2,board_reported=false,status='failed' WHERE id=$1",
                run_id,
                working["revision"],
            )
            await work.commit()
        ready = asyncio.Barrier(2)
        nowait_failed = asyncio.Event()
        release = asyncio.Event()
        locked = asyncio.Event()

        async def hold_close() -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as closing:
                await closing.connection.fetchval(
                    "SELECT true FROM projects WHERE id=$1 FOR UPDATE", UUID(project)
                )
                locked.set()
                await ready.wait()
                await release.wait()
                await closing.commit()

        async def settle_close() -> None:
            await ready.wait()
            await settle(nowait_failed)

        closer = asyncio.create_task(hold_close())
        await locked.wait()
        close_request = asyncio.create_task(
            client.post(f"/api/spaces/{space}/projects/{project}/close", json={"cancelRuns": True})
        )
        settler = asyncio.create_task(settle_close())
        finished = False
        try:
            await asyncio.wait_for(nowait_failed.wait(), timeout=5)
            finished = True
        finally:
            release.set()
            await closer
            if not finished:
                for task in (close_request, settler):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(close_request, settler, return_exceptions=True)
        (await asyncio.wait_for(close_request, timeout=5)).raise_for_status()
        await asyncio.wait_for(settler, timeout=5)
    finally:
        await client.aclose()


async def _refused_captures(
    http: httpx.AsyncClient, space: str, thread: str, capture: str, project: str
) -> None:
    posts = [
        (f"/api/spaces/{space}/captures", {"requestId": str(uuid4()), "body": "Note"}),
        (
            f"/api/spaces/{space}/captures/{capture}/file",
            {
                "requestId": str(uuid4()),
                "projectId": project,
                "title": "Filed",
                "body": "Note",
            },
        ),
        (f"/api/spaces/{space}/captures/{capture}/discard", None),
        (
            f"/api/spaces/{space}/threads/{thread}/file-work",
            {"requestId": str(uuid4()), "body": "Note"},
        ),
    ]
    for path, payload in posts:
        response = await http.post(path, json=payload)
        assert response.status_code == 404, path
        assert response.json()["code"] == "boards_disabled"


@pytest.mark.asyncio
async def test_capture_mutations_fail_closed_for_each_boards_switch(
    app_pool: DatabasePool,
) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    headers = {"authorization": "Bearer " + tickets.issue("access", owner)}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=BOARDS)),
        base_url="https://localhost",
        headers=headers,
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        model, bot = uuid4(), uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                owner.user_id,
            )
            await work.commit()
        thread = (
            (
                await client.post(
                    f"/api/spaces/{space}/bots/{bot}/threads", json={"title": "Private"}
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        capture = (
            (
                await client.post(
                    f"/api/spaces/{space}/captures",
                    json={"requestId": str(uuid4()), "body": "Keep"},
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=OFF)),
            base_url="https://localhost",
            headers=headers,
        ) as denied:
            await _refused_captures(denied, space, thread, capture, project)
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE spaces SET settings=settings || '{"allow_project_boards":false}'::jsonb
                   WHERE id=sys.current_space()"""
            )
            await work.commit()
        await _refused_captures(client, space, thread, capture, project)
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE spaces SET settings=settings || '{"allow_project_boards":true}'::jsonb
                   WHERE id=sys.current_space()"""
            )
            await work.connection.execute(
                "UPDATE projects SET board_enabled=false WHERE id=$1", UUID(project)
            )
            await work.commit()
        filed = await client.post(
            f"/api/spaces/{space}/captures/{capture}/file",
            json={
                "requestId": str(uuid4()),
                "projectId": project,
                "title": "Filed",
                "body": "Keep",
            },
        )
        assert filed.status_code == 404
        work_file = await client.post(
            f"/api/spaces/{space}/threads/{thread}/file-work",
            json={
                "requestId": str(uuid4()),
                "body": "Note",
                "projectId": project,
                "title": "Shared",
            },
        )
        assert work_file.status_code == 404
        (
            await client.post(
                f"/api/spaces/{space}/captures",
                json={"requestId": str(uuid4()), "body": "Still open"},
            )
        ).raise_for_status()
        (await client.post(f"/api/spaces/{space}/captures/{capture}/discard")).raise_for_status()
        (
            await client.post(
                f"/api/spaces/{space}/threads/{thread}/file-work",
                json={"requestId": str(uuid4()), "body": "Private note"},
            )
        ).raise_for_status()


@pytest.mark.asyncio
async def test_card_edit_validation_precedence(app_pool: DatabasePool) -> None:
    client, space, _ = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        path = f"/api/spaces/{space}/projects/{project}/board/cards/1"
        malformed = await client.put(
            path, content=b"{", headers={"content-type": "application/json"}
        )
        assert malformed.status_code == 400
        listed = await client.put(path, json={**_edit(card), "stage": ["backlog"]})
        assert listed.status_code == 400
        mapped = await client.put(path, json={**_edit(card), "stage": {"name": "backlog"}})
        assert mapped.status_code == 400
        missing = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/9",
            json={**_edit(card), "stage": "backlog"},
        )
        assert missing.status_code == 404
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board", json={"enabled": False}
            )
        ).raise_for_status()
        disabled = await client.put(path, json={**_edit(card), "stage": "backlog"})
        assert disabled.status_code == 404
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board", json={"enabled": True}
            )
        ).raise_for_status()
        anonymous = await client.put(
            path,
            json={**_edit(card), "stage": "backlog"},
            headers={"authorization": "Bearer invalid"},
        )
        assert anonymous.status_code == 401
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_review_authority_drop_unblock_and_complete(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Review", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        reviewed = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, needsReview=True, reviewUserId=str(member.user_id)),
                )
            )
            .raise_for_status()
            .json()
        )
        dropped = await client.put(
            f"/api/spaces/{space}/projects/{project}/board/cards/1",
            json=_edit(reviewed, stage="dropped", needsReview=False, reviewUserId=None),
        )
        assert dropped.status_code == 403
        blocked = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(reviewed, stage="blocked", blocked="Wait"),
                )
            )
            .raise_for_status()
            .json()
        )
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "UPDATE board_cards SET resume_stage='planned' WHERE project_id=$1 AND number=1",
                UUID(project),
            )
            revision = await work.connection.fetchval(
                "SELECT revision FROM board_cards WHERE project_id=$1 AND number=1",
                UUID(project),
            )
            await work.commit()
        refused = await client.post(
            f"/api/spaces/{space}/projects/{project}/board/cards/1/unblock",
            json={"revision": revision},
        )
        assert refused.status_code == 409
        assert "pending review" in refused.json()["title"]
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        current = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    headers=member_headers,
                )
            )
            .raise_for_status()
            .json()
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards/1/review",
                json={"revision": current["revision"], "decision": "accept"},
                headers=member_headers,
            )
        ).raise_for_status()
        accepted = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/cards/1"))
            .raise_for_status()
            .json()
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards/1/unblock",
                json={"revision": accepted["revision"]},
            )
        ).raise_for_status()
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(
                        (
                            await client.get(
                                f"/api/spaces/{space}/projects/{project}/board/cards/1"
                            )
                        ).json(),
                        stage="working",
                    ),
                )
            )
            .raise_for_status()
            .json()
        )
        reviewed = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, needsReview=True, reviewUserId=str(owner.user_id)),
                )
            )
            .raise_for_status()
            .json()
        )
        done = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(
                        reviewed,
                        stage="complete",
                        summary="Reviewed",
                        needsReview=False,
                        reviewUserId=None,
                    ),
                )
            )
            .raise_for_status()
            .json()
        )
        assert done["stage"] == "complete"
        assert done["needsReview"] is False
        assert blocked["stage"] == "blocked"


@pytest.mark.asyncio
async def test_needs_you_completed_run_and_departed_principal(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        run_id, _, _ = await _seed_board_run(
            app_pool,
            space,
            owner.user_id,
            project,
            int(working["revision"]),
            principal=member.user_id,
        )
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "UPDATE runs SET status='completed',board_reported=false WHERE id=$1", run_id
            )
            await work.commit()
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        desk = (
            (await client.get(f"/api/spaces/{space}/projects/desk", headers=member_headers))
            .raise_for_status()
            .json()
        )
        stopped = next(row for row in desk["needsYou"] if row["kind"] == "stopped_run")
        assert stopped["threadId"]
        assert stopped["runId"] == str(run_id)
        (
            await client.put(
                f"/api/spaces/{space}/projects/{project}/board/cards/1",
                json=_edit(working, stage="blocked", blocked="Hold"),
            )
        ).raise_for_status()
        desk = (
            (await client.get(f"/api/spaces/{space}/projects/desk", headers=member_headers))
            .raise_for_status()
            .json()
        )
        routed = next(row for row in desk["needsYou"] if row["number"] == 1)
        assert routed["kind"] == "blocked_routed"
        assert routed["threadId"] == stopped["threadId"]
        preview = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/close-preview"))
            .raise_for_status()
            .json()
        )
        owner_desk = (
            (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        )
        assert preview["needsYou"] == len(
            [row for row in owner_desk["needsYou"] if row.get("projectId") == project]
        )
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute("DELETE FROM memberships WHERE id=$1", membership)
            await work.commit()
        desk = (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        assert any(
            row["kind"] == "blocked_routed" and row["number"] == 1 for row in desk["needsYou"]
        )
        preview = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/close-preview"))
            .raise_for_status()
            .json()
        )
        assert preview["needsYou"] >= 1


@pytest.mark.asyncio
async def test_membership_delete_does_not_deadlock_card_edit(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Assign", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        started = asyncio.Barrier(2)

        async def remove() -> str:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
            ).begin() as work:
                await started.wait()
                await work.connection.execute("DELETE FROM memberships WHERE id=$1", membership)
                await work.commit()
            return "removed"

        async def assign() -> int:
            await started.wait()
            response = await client.put(
                f"/api/spaces/{space}/projects/{project}/board/cards/1",
                json=_edit(card, memberId=str(membership)),
            )
            return response.status_code

        removed, status = await asyncio.wait_for(
            asyncio.gather(remove(), assign()),
            timeout=5,
        )
        assert removed == "removed"
        assert status in {200, 400}


@pytest.mark.asyncio
async def test_expired_project_upload_does_not_move_project(
    app_pool: DatabasePool, tmp_path: Path
) -> None:
    from drover.files import FileSettings
    from drover.files.inspection import FileFacts
    from drover.files.service import Files, _Hold
    from drover.files.storage import SavedFile

    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        files = Files(
            app_pool,
            FileSettings(tmp_path / "stored", max_file_bytes=64, max_space_bytes=128),
            UUID(space),
            user,
        )
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            stamp = await work.connection.fetchval(
                "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
            )
        hold = _Hold(uuid4(), 4, 0)
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                "INSERT INTO file_byte_reservations(id,space_id,bytes) VALUES($1,$2,4)",
                hold.id,
                UUID(space),
            )
            await work.connection.execute("DELETE FROM file_byte_reservations WHERE id=$1", hold.id)
            await work.commit()
        facts = FileFacts("text", "text/plain")
        kept = await files._keep_project(
            UUID(project),
            hold,
            "k",
            "gone.txt",
            SavedFile(4, "0" * 64, b"abcd"),
            facts,
            None,
        )
        assert kept == "upload_expired"
        oversized_hold = _Hold(uuid4(), 4, 0)
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                "INSERT INTO file_byte_reservations(id,space_id,bytes) VALUES($1,$2,4)",
                oversized_hold.id,
                UUID(space),
            )
            await work.commit()
        oversized = await files._keep_project(
            UUID(project),
            oversized_hold,
            "k2",
            "big.txt",
            SavedFile(8, "1" * 64, b"abcdefgh"),
            facts,
            None,
        )
        assert oversized == "space_full"
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            assert (
                await work.connection.fetchval(
                    "SELECT last_moved_at FROM projects WHERE id=$1", UUID(project)
                )
                == stamp
            )
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_private_thread_ids_require_audience(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                uuid4(),
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        run_id, thread, _ = await _seed_board_run(
            app_pool,
            space,
            owner.user_id,
            project,
            int(working["revision"]),
            principal=member.user_id,
            status="running",
        )
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        visible = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    headers=member_headers,
                )
            )
            .raise_for_status()
            .json()
        )
        assert visible["liveThreadId"] == str(thread)
        assert visible["liveRunId"] == str(run_id)
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "UPDATE runs SET status='failed',board_reported=false WHERE id=$1", run_id
            )
            await work.commit()
        visible_desk = (
            (await client.get(f"/api/spaces/{space}/projects/desk", headers=member_headers))
            .raise_for_status()
            .json()
        )
        assert any(
            row["kind"] == "stopped_run"
            and row["runId"] == str(run_id)
            and row["threadId"] == str(thread)
            for row in visible_desk["needsYou"]
        )
        hidden_run, hidden_thread, _ = await _seed_board_run(
            app_pool,
            space,
            owner.user_id,
            project,
            int(working["revision"]),
            principal=member.user_id,
            audience=owner.user_id,
            status="running",
        )
        assert hidden_run > run_id
        board = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board", headers=member_headers
                )
            )
            .raise_for_status()
            .json()
        )
        assert board["cards"][0]["hasLiveRun"] is True
        assert board["cards"][0]["liveThreadId"] is None
        assert board["cards"][0]["liveRunId"] is None
        detail = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    headers=member_headers,
                )
            )
            .raise_for_status()
            .json()
        )
        assert detail["hasLiveRun"] is True
        assert detail["liveThreadId"] is None
        assert detail["liveRunId"] is None
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "UPDATE runs SET status='failed',board_reported=false WHERE id=$1", hidden_run
            )
            await work.commit()
        desk = (
            (await client.get(f"/api/spaces/{space}/projects/desk", headers=member_headers))
            .raise_for_status()
            .json()
        )
        assert not any(row["kind"] == "stopped_run" for row in desk["needsYou"])
        assert all(row.get("threadId") != str(hidden_thread) for row in desk["needsYou"])


@pytest.mark.asyncio
async def test_departed_reviewer_requires_admin_recovery(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    reviewer = await Accounts(app_pool).register(
        "reviewer@hub.test", "Reviewer", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        review_membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                review_membership,
                UUID(space),
                reviewer.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Review", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        reviewed = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(working, needsReview=True, reviewUserId=str(reviewer.user_id)),
                )
            )
            .raise_for_status()
            .json()
        )
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute("DELETE FROM memberships WHERE id=$1", review_membership)
            await work.commit()
        member_headers = {"authorization": "Bearer " + tickets.issue("access", member)}
        for payload in (
            _edit(reviewed, stage="complete", summary="Done"),
            _edit(reviewed, stage="complete", summary="Done", needsReview=False, reviewUserId=None),
            _edit(reviewed, stage="dropped", needsReview=True, reviewUserId=str(reviewer.user_id)),
            _edit(reviewed, stage="dropped", needsReview=False, reviewUserId=None),
        ):
            refused = await client.put(
                f"/api/spaces/{space}/projects/{project}/board/cards/1",
                json=payload,
                headers=member_headers,
            )
            assert refused.status_code == 403, payload
        recovered = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(reviewed, reviewUserId=str(owner.user_id)),
                )
            )
            .raise_for_status()
            .json()
        )
        assert recovered["reviewUserId"] == str(owner.user_id)
        done = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(
                        recovered,
                        stage="complete",
                        summary="Recovered",
                        needsReview=False,
                        reviewUserId=None,
                    ),
                )
            )
            .raise_for_status()
            .json()
        )
        assert done["stage"] == "complete"


@pytest.mark.asyncio
async def test_revocation_cancels_live_run_after_card_completes(app_pool: DatabasePool) -> None:
    owner = await Accounts(app_pool).create_first(
        "owner@hub.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await Accounts(app_pool).register(
        "member@hub.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, policy=BOARDS)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        membership = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
                membership,
                UUID(space),
                member.user_id,
            )
            await work.commit()
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Plan", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        run_id, _, _ = await _seed_board_run(
            app_pool,
            space,
            owner.user_id,
            project,
            int(working["revision"]),
            principal=member.user_id,
            status="running",
        )
        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE board_cards SET stage='complete',summary='Done',blocked='',
                   resume_stage=NULL,needs_review=false,review_user_id=NULL
                   WHERE project_id=$1 AND number=1""",
                UUID(project),
            )
            await work.connection.execute("DELETE FROM memberships WHERE id=$1", membership)
            cancelled = await work.connection.fetchval(
                "SELECT cancel_requested_at IS NOT NULL FROM runs WHERE id=$1", run_id
            )
            await work.commit()
        assert cancelled


@pytest.mark.asyncio
async def test_shared_thread_move_does_not_deadlock_project_delete(
    app_pool: DatabasePool,
) -> None:
    from drover.projects import remove_project
    from drover.threads.service import Threads
    from drover.worker.execute import Runner
    from drover.worker.ledger import Claim

    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        (
            await client.post(
                f"/api/spaces/{space}/projects/{project}/board/cards",
                json={"title": "Plan", "requestId": str(uuid4())},
            )
        ).raise_for_status()
        model, bot, thread, run = uuid4(), uuid4(), uuid4(), uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                user,
            )
            await work.connection.execute(
                """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,project_id)
                   VALUES($1,$2,sys.everyone(),$3,$4,'Shared','chat',$5)""",
                thread,
                UUID(space),
                bot,
                user,
                UUID(project),
            )
            await work.commit()

        locked = asyncio.Event()
        release = asyncio.Event()

        async def hold() -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), user)
            ).begin() as work:
                await work.connection.fetchval(
                    "SELECT true FROM projects WHERE id=$1 FOR UPDATE", UUID(project)
                )
                locked.set()
                await release.wait()
                await work.commit()

        holder = asyncio.create_task(hold())
        await locked.wait()
        sender = asyncio.create_task(
            Threads(app_pool, UUID(space), user).send(thread, "Hello", False, policy=BOARDS)
        )
        await asyncio.sleep(0.05)
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.fetchval(
                "SELECT true FROM threads WHERE id=$1 FOR UPDATE NOWAIT", thread
            )
            await work.commit()
        release.set()
        await holder
        await asyncio.wait_for(sender, timeout=5)

        locked = asyncio.Event()
        release = asyncio.Event()
        holder = asyncio.create_task(hold())
        await locked.wait()
        deleter = asyncio.create_task(
            remove_project(app_pool, UUID(space), user, UUID(project), include_board=True)
        )
        sender = asyncio.create_task(
            Threads(app_pool, UUID(space), user).send(thread, "Again", False, policy=BOARDS)
        )
        await asyncio.sleep(0.05)
        release.set()
        await holder
        del_result, send_result = await asyncio.wait_for(
            asyncio.gather(deleter, sender, return_exceptions=True), timeout=5
        )
        from drover.http import Problem

        assert not isinstance(del_result, BaseException), del_result
        if isinstance(send_result, BaseException):
            assert isinstance(send_result, Problem) and send_result.status in {404, 409}, (
                send_result
            )

        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        other_project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Other"}))
            .raise_for_status()
            .json()["id"]
        )
        thread, run = uuid4(), uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,project_id)
                   VALUES($1,$2,sys.everyone(),$3,$4,'Shared','chat',$5)""",
                thread,
                UUID(space),
                bot,
                user,
                UUID(project),
            )
            await work.commit()
        locked = asyncio.Event()
        release = asyncio.Event()
        holder = asyncio.create_task(hold())
        await locked.wait()
        deleter = asyncio.create_task(
            remove_project(app_pool, UUID(space), user, UUID(project), include_board=False)
        )
        reassigner = asyncio.create_task(
            Threads(app_pool, UUID(space), user).assign(thread, UUID(other_project))
        )
        await asyncio.sleep(0.05)
        release.set()
        await holder
        del_assign, assign_res = await asyncio.wait_for(
            asyncio.gather(deleter, reassigner, return_exceptions=True), timeout=5
        )
        assert not isinstance(del_assign, BaseException), del_assign
        if isinstance(assign_res, BaseException):
            assert isinstance(assign_res, Problem) and assign_res.status in {404, 409}, assign_res

        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        thread, run = uuid4(), uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,project_id)
                   VALUES($1,$2,sys.everyone(),$3,$4,'Shared','chat',$5)""",
                thread,
                UUID(space),
                bot,
                user,
                UUID(project),
            )
            await work.connection.execute(
                """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
                   depth,status,tainted,attempt,last_event_seq,requires_call_approval,lease_owner,
                   lease_expires_at)
                   VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0,false,'worker',
                          now()+interval '5 minutes')""",
                run,
                UUID(space),
                thread,
                bot,
                user,
            )
            await work.commit()

        async def unused(_claim: Claim) -> AsyncIterator[AgentEvent]:
            raise RuntimeError("unused")
            yield  # pragma: no cover

        runner = Runner(app_pool, unused, BOARDS)
        claim = Claim(run, UUID(space), user, "worker", 1, thread, bot, UUID(int=0))
        locked = asyncio.Event()
        release = asyncio.Event()
        holder = asyncio.create_task(hold())
        await locked.wait()
        finisher = asyncio.create_task(runner._finish(claim, None, "completed", None))
        await asyncio.sleep(0.05)
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.fetchval(
                "SELECT true FROM threads WHERE id=$1 FOR UPDATE NOWAIT", thread
            )
            await work.commit()
        release.set()
        await holder
        await asyncio.wait_for(finisher, timeout=5)
        deleter = asyncio.create_task(
            remove_project(app_pool, UUID(space), user, UUID(project), include_board=False)
        )
        await asyncio.wait_for(deleter, timeout=5)
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_blocked_card_create_is_atomic_and_idempotent(app_pool: DatabasePool) -> None:
    client, space, _ = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        request_id = str(uuid4())
        created = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={
                        "title": "Hold",
                        "body": "Notes",
                        "blocked": "Waiting",
                        "requestId": request_id,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert created["stage"] == "blocked"
        assert created["blocked"] == "Waiting"
        assert created["resumeStage"] == "planned"
        edited = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(created, title="Hold edited"),
                )
            )
            .raise_for_status()
            .json()
        )
        retried = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={
                        "title": "Hold",
                        "body": "Notes",
                        "blocked": "Waiting",
                        "requestId": request_id,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert retried["title"] == "Hold edited"
        assert retried["revision"] == edited["revision"]
        assert retried["blocked"] == "Waiting"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_repositories_return_requested_event(app_pool: DatabasePool) -> None:
    events = Policy.resolve(overrides={"AllowProjectBoards": "true", "AllowGitHostEvents": "true"})
    client, space, user = await _owner(app_pool, events)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        account, source, oldest = uuid4(), uuid4(), uuid4()
        async with TenantScope(app_pool.raw_pool, TenantContext(UUID(space), user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO git_accounts(id,space_id,host,external_id,login,kind,connected_by_user_id)
                   VALUES($1,$2,'github','81','owner','organization',$3)""",
                account,
                UUID(space),
                user,
            )
            await work.connection.execute(
                """INSERT INTO board_sources(space_id,id,project_id,account_id,host,installation,
                   repository,name)
                   VALUES($1,$2,$3,$4,'github','81','sample','sample/release')""",
                UUID(space),
                source,
                UUID(project),
                account,
            )
            await work.connection.execute(
                """INSERT INTO board_events(space_id,id,source_id,kind,object_key,head,happened,card)
                   VALUES($1,$2,$3,'open','1','aaa',now()-interval '2 days',1)""",
                UUID(space),
                oldest,
                source,
            )
            for index in range(100):
                await work.connection.execute(
                    """INSERT INTO board_events(space_id,id,source_id,kind,object_key,head,happened)
                       VALUES($1,$2,$3,'open',$4,'bbb',now())""",
                    UUID(space),
                    uuid4(),
                    source,
                    str(index + 2),
                )
            await work.commit()
        listed = (
            (await client.get(f"/api/spaces/{space}/projects/{project}/board/repositories"))
            .raise_for_status()
            .json()
        )
        assert all(row["id"] != str(oldest) for row in listed["activity"])
        requested = (
            (
                await client.get(
                    f"/api/spaces/{space}/projects/{project}/board/repositories",
                    params={"eventId": str(oldest)},
                )
            )
            .raise_for_status()
            .json()
        )
        assert any(row["id"] == str(oldest) for row in requested["activity"])
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_retry_run_hides_stale_stopped_run_on_desk(app_pool: DatabasePool) -> None:
    client, space, user = await _owner(app_pool, BOARDS)
    try:
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        card = (
            (
                await client.post(
                    f"/api/spaces/{space}/projects/{project}/board/cards",
                    json={"title": "Retry", "requestId": str(uuid4())},
                )
            )
            .raise_for_status()
            .json()
        )
        working = (
            (
                await client.put(
                    f"/api/spaces/{space}/projects/{project}/board/cards/1",
                    json=_edit(card, stage="working"),
                )
            )
            .raise_for_status()
            .json()
        )
        failed_run, _, _ = await _seed_board_run(
            app_pool,
            space,
            user,
            project,
            int(working["revision"]),
            principal=user,
            status="failed",
        )
        desk_before = (
            (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        )
        assert any(
            row["kind"] == "stopped_run" and row["runId"] == str(failed_run)
            for row in desk_before["needsYou"]
        )
        await _seed_board_run(
            app_pool,
            space,
            user,
            project,
            int(working["revision"]),
            principal=user,
            status="queued",
        )
        desk_after = (
            (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        )
        assert all(row.get("runId") != str(failed_run) for row in desk_after["needsYou"])
    finally:
        await client.aclose()
