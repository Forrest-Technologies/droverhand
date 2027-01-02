"""Exercise the board through the same authenticated transport as project members."""

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.agents.events import AgentEvent, RunFinished
from drover.app import create_app
from drover.board_runs import current
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.providers.failures import from_status
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, claim_next
from drover.worker.tools import Governor

BOARDS = Policy.resolve(overrides={"AllowProjectBoards": "true"})


@pytest.fixture
async def session(app_pool: DatabasePool) -> AsyncIterator[httpx.AsyncClient]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first("owner@boards.test", "Owner", secrets.token_urlsafe(24))
    member = await accounts.register(
        "member@boards.test", "Member", secrets.token_urlsafe(24), None
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(
        app_pool,
        tickets,
        policy=Policy.resolve(
            "self_hosted", {"MaxBoardCardsPerProject": "3", "AllowProjectBoards": "true"}
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        url = f"/api/spaces/{space}/projects"
        project = (
            (await client.post(url, json={"name": "Sample board"})).raise_for_status().json()["id"]
        )
        client.base_url = f"https://localhost{url}/{project}/"
        bearer = "Bearer " + tickets.issue("access", member)
        assert (await client.get("board", headers={"authorization": bearer})).status_code == 404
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
        assert (
            await client.put("board", json={"enabled": True}, headers={"authorization": bearer})
        ).status_code == 403
        (await client.get("board")).raise_for_status()
        pref = f"https://localhost{url}/board-preference"
        assert not (await client.get("")).json()["showProjectBoards"]
        (await client.put("board", json={"enabled": True})).raise_for_status()
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        assert (await client.get("")).json()["showProjectBoards"]
        (await client.put("board", json={"enabled": True})).raise_for_status()
        client.headers["authorization"] = bearer
        assert not (await client.get("")).json()["showProjectBoards"]
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        assert (await client.get("")).json()["showProjectBoards"]
        (await client.put(pref, json={"enabled": False})).raise_for_status()
        hidden = (await client.get("")).json()
        assert not hidden["showProjectBoards"]
        (await client.get("board")).raise_for_status()
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        yield client


def edit(card: dict[str, object], **changes: object) -> dict[str, object]:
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


async def test_board_members_and_history(session: httpx.AsyncClient) -> None:
    c = session
    board = (await c.get("board")).raise_for_status().json()
    assert board["cards"] == []
    assert [m["name"] for m in board["members"]] == ["Member", "Owner"]
    new = {"title": "Check the release", "requestId": str(uuid4())}
    first, second = await asyncio.gather(*(c.post("board/cards", json=new) for _ in range(2)))
    assert first.raise_for_status().json() == second.raise_for_status().json()
    card = first.json()
    path = "board/cards/1"
    assert (await c.get(path)).raise_for_status().json() == card
    for invalid in [
        {"memberId": str(uuid4())},
        {"botId": str(uuid4())},
        {"stage": "complete"},
        {"title": "  "},
        {"title": "bad\x00text"},
        {"summary": "Hidden"},
    ]:
        assert (await c.put(path, json=edit(card, **invalid))).status_code == 400
    change = edit(
        card, memberId=board["members"][0]["id"], stage="blocked", blocked="Awaiting logs"
    )
    blocked = (await c.put(path, json=change)).raise_for_status().json()
    assert (await c.put(path, json=change)).status_code == 409
    assert (await c.put(path, json=edit(blocked, stage="planned"))).status_code == 409
    cleared = (
        (await c.post(path + "/unblock", json={"revision": blocked["revision"]}))
        .raise_for_status()
        .json()
    )
    comment = (
        (await c.post(path + "/comments", json={"body": "Logs arrived"}))
        .raise_for_status()
        .json()["comments"][0]
    )
    assert comment["author"] == "Member" and comment["body"] == "Logs arrived"
    assert (await c.get(path, params={"before": comment["id"]})).json()["comments"] == []
    done = (
        (await c.put(path, json=edit(cleared, stage="complete", summary="Verified")))
        .raise_for_status()
        .json()
    )
    assert done["summary"] == "Verified"
    assert (await c.put(path, json=edit(done, stage="planned"))).status_code == 409


async def test_graph_is_serialized_and_capped(session: httpx.AsyncClient) -> None:
    c = session
    cards = [
        (await c.post("board/cards", json={"title": title, "requestId": str(uuid4())}))
        .raise_for_status()
        .json()
        for title in ("Write", "Check", "Ship")
    ]
    assert (
        await c.post("board/cards", json={"title": "Later", "requestId": str(uuid4())})
    ).status_code == 409
    results = await asyncio.gather(
        *(c.put(f"board/cards/{n}", json=edit(cards[n - 1], parents=[3 - n])) for n in (1, 2))
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    dropped = (
        (await c.put("board/cards/3", json=edit(cards[2], stage="dropped")))
        .raise_for_status()
        .json()
    )
    assert dropped["stage"] == "dropped"
    assert (await c.get("board/cards/3")).json() == dropped
    child = next(r.json() for r in results if r.status_code == 200)
    parent = child["parents"][0]
    path = "board/cards/" + str(child["number"])
    assert (await c.put(path, json=edit(child, stage="working"))).status_code == 409
    parent_path = f"board/cards/{parent}"
    assert (
        await c.put(parent_path, json=edit(cards[parent - 1], stage="dropped"))
    ).status_code == 409
    (
        await c.put(parent_path, json=edit(cards[parent - 1], stage="complete", summary="Checked"))
    ).raise_for_status()
    (await c.put(path, json=edit(child, stage="working"))).raise_for_status()


async def test_board_disable_policy_and_explicit_removal(app_pool: DatabasePool) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first("owner@boards.test", "Owner", secrets.token_urlsafe(24))
    tickets = Tickets([Fernet.generate_key()])
    headers = {"authorization": "Bearer " + tickets.issue("access", owner)}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=BOARDS)),
        base_url="https://localhost",
        headers=headers,
    ) as c:
        space = (await c.get("/api/session")).json()["spaces"][0]["id"]
        url = f"/api/spaces/{space}/projects"
        url += "/" + (await c.post(url, json={"name": "Sample"})).json()["id"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=create_app(
                    app_pool,
                    tickets,
                    policy=Policy.resolve(overrides={"AllowProjectBoards": "false"}),
                )
            ),
            base_url=c.base_url,
            headers=headers,
        ) as off:
            assert not (await off.get(url)).json()["boardsAllowed"]
            pref = f"/api/spaces/{space}/projects/board-preference"
            assert (await off.put(pref, json={"enabled": True})).status_code == 403
            assert (await off.put(url + "/board", json={"enabled": True})).status_code == 403
        path = url + "/board"
        (await c.put(path, json={"enabled": True})).raise_for_status()
        (
            await c.post(path + "/cards", json={"title": "Plan", "requestId": str(uuid4())})
        ).raise_for_status()

        async def settings(allowed: bool) -> None:
            async with TenantScope(
                app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
            ).begin() as work:
                await work.connection.execute(
                    """UPDATE spaces SET settings=settings ||
                    jsonb_build_object('allow_project_boards',$1::boolean,'max_board_cards_per_project',1)
                    WHERE id=sys.current_space()""",
                    allowed,
                )
                await work.commit()

        await settings(False)
        assert not (await c.get(url)).json()["boardsAllowed"]
        assert (await c.get(path)).status_code == 404
        assert (await c.put(path, json={"enabled": True})).status_code == 403
        await settings(True)
        assert (
            await c.post(path + "/cards", json={"title": "Extra", "requestId": str(uuid4())})
        ).status_code == 409
        policy = Policy.resolve("hosted", protected_keys=True, terms="1")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=policy)),
            base_url=c.base_url,
            headers=headers,
        ) as locked:
            assert (await locked.get(path)).status_code == 404
            assert (await locked.put(path, json={"enabled": True})).status_code == 403
        (await c.put(path, json={"enabled": False})).raise_for_status()
        assert (await c.get(path)).status_code == 404
        assert (await c.delete(url)).status_code == 409
        (await c.put(path, json={"enabled": True})).raise_for_status()
        assert (await c.get(path)).json()["cards"][0]["title"] == "Plan"
        assert (await c.delete(url + "?includeBoard=true")).status_code == 204


@pytest.fixture
async def dispatch(
    app_pool: DatabasePool,
) -> AsyncIterator[tuple[httpx.AsyncClient, str, Claim, UUID]]:
    owner = await Accounts(app_pool).create_first(
        "owner@boards.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets, policy=BOARDS)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as c:
        space = UUID((await c.get("/api/session")).json()["spaces"][0]["id"])
        model, allowed, other = uuid4(), uuid4(), uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(space, owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
            VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                space,
            )
            for bot, handle in ((allowed, "assigned"), (other, "other")):
                await work.connection.execute(
                    """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                VALUES($1,$2,$3,$3,'','',$4,'model','private','{}','active',0,$5)""",
                    bot,
                    space,
                    handle,
                    model,
                    owner.user_id,
                )
            await work.commit()
        projects = f"/api/spaces/{space}/projects"
        project = (
            (await c.post(projects, json={"name": "Sample", "botIds": [str(allowed)]}))
            .raise_for_status()
            .json()["id"]
        )
        board = f"{projects}/{project}/board"
        tools = f"/api/spaces/{space}/bots/{allowed}/tools"
        entries = (await c.get(tools)).raise_for_status().json()
        names = {t["name"] for t in entries if t["name"].startswith("board.")}
        assert names == {"board.read", "board.report", "board.plan"}
        card = (
            (await c.post(board + "/cards", json={"title": "Sample", "requestId": str(uuid4())}))
            .raise_for_status()
            .json()
        )
        for refused in (space, other):
            assert (
                await c.put(board + "/cards/1", json=edit(card, botId=str(refused)))
            ).status_code == 400
        assert (
            await c.put(board + "/cards/1", json=edit(card, botId=str(allowed)))
        ).raise_for_status().json()["botId"] == str(allowed)
        url = board + "/cards/1"
        ready = (
            (await c.put(url, json=edit((await c.get(url)).json(), stage="planned")))
            .raise_for_status()
            .json()
        )
        start = edit(ready, startBot=True)
        assert (await c.put(url, json=start)).status_code == 409
        async with TenantScope(
            app_pool.raw_pool, TenantContext(space, owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
                VALUES($1,$2,$2,0) ON CONFLICT DO NOTHING""",
                space,
                allowed,
            )
            await work.connection.execute(
                """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
                SELECT space_id,$1,id,'allow','current' FROM tools WHERE name IN ('time.now','board.read','board.plan','board.report')""",
                allowed,
            )
            await work.commit()
        assert (await c.put(url, json=start | {"title": "Changed"})).status_code == 409
        results = await asyncio.gather(c.put(url, json=start), c.put(url, json=start))
        assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
        working = (await c.get(url)).json()
        assert working["stage"] == "working"

        claim = await claim_next(app_pool)
        assert claim and claim.board_work and claim.audience == owner.user_id

        yield c, board, claim, other


Dispatch = tuple[httpx.AsyncClient, str, Claim, UUID]


async def test_revoke_dispatch(app_pool: DatabasePool, dispatch: Dispatch) -> None:
    c, board, claim, _ = dispatch
    url = board + "/cards/1"
    allowed = claim.bot
    working = (await c.get(url)).json()
    governor = Governor(app_pool, claim, BOARDS)
    async with claim.begin(app_pool) as work:
        run = await claim.lock(work)
        assert run["tainted"] and run["requires_call_approval"] and not run["trigger_message_id"]
        assert not await work.connection.fetchval(
            "SELECT true FROM messages WHERE thread_id=$1", claim.thread
        )
        assert working["hasLiveRun"] and working["liveRunId"] == str(claim.run)
        assert working["liveThreadId"] == str(claim.thread)
        assert await work.connection.fetchval(
            "SELECT true FROM audit_log WHERE action='board.requested' AND actor_id=$1",
            claim.user,
        )
    await governor.prepare()
    assert set(governor.offered) == {"board_read", "board_report", "board_plan"}
    assert governor.offered["board_report"].effect == governor.offered["board_plan"].effect == "ask"
    report = ToolCallRequest(
        str(claim.run),
        "update",
        str(governor.offered["board_report"].id),
        "board_report",
        {"action": "done", "text": "Private"},
        True,
    )
    assert (await governor.invoke(report)).is_error
    read = ToolCallRequest(
        str(claim.run), "read", str(governor.offered["board_read"].id), "board_read", {}, False
    )
    assert not (await governor.invoke(read)).is_error
    async with claim.begin(app_pool) as work:
        await work.connection.execute(
            "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2",
            allowed,
            governor.offered["board_read"].id,
        )
        assert not await governor.grants(work)
        assert (await claim.lock(work))["cancel_requested_at"]
        await work.commit()
    (await c.put(url, json=edit(working, stage="planned"))).raise_for_status()
    async with claim.begin(app_pool) as work:
        assert (await claim.lock(work))["cancel_requested_at"]
        assert not await governor.grants(work)


@pytest.mark.parametrize(
    "scenario",
    [
        "retry",
        "cancel",
        "approve",
        "disable",
        "instructions",
        "reparent",
        "space",
        "plan",
        "invalid_target",
    ],
)
async def test_board_run_lifecycle(
    app_pool: DatabasePool, dispatch: Dispatch, scenario: str
) -> None:
    c, board, claim, other = dispatch
    url = board + "/cards/1"
    allowed, space = claim.bot, claim.space
    planning = scenario in {"plan", "invalid_target"}
    tool = "board_plan" if planning else "board_report"
    args = (
        {"title": "New card", "body": "Plan"}
        if planning
        else {"action": "review", "text": "Ready to inspect"}
    )
    if scenario == "invalid_target":
        args["botId"] = str(other)

    async def execute(attempt: Claim) -> AsyncIterator[AgentEvent]:
        if scenario == "retry":
            raise from_status(503)
        yield ApprovalRequested(
            "consent",
            "publish",
            tool,
            json.dumps(args),
        )
        yield RunFinished("waiting")

    runner = Runner(app_pool, execute, BOARDS)
    if scenario == "retry":
        await runner.run(claim)
        for retry in (1, 2):
            next_run = await claim_next(app_pool)
            assert next_run
            async with next_run.begin(app_pool) as work:
                assert (await next_run.lock(work))["board_retry"] == retry
            await runner.run(next_run)
        assert not await claim_next(app_pool)
        assert (await c.get(url)).json()["blocked"]
        return
    await runner.run(claim)
    async with claim.begin(app_pool) as work:
        assert (
            await work.connection.fetchval("SELECT status FROM runs WHERE id=$1", claim.run)
            == "waiting"
        )
        call = await work.connection.fetchrow("SELECT * FROM tool_calls WHERE run_id=$1", claim.run)
        assert call
    if scenario in {"instructions", "reparent", "space"}:
        async with claim.begin(app_pool) as work:
            db = work.connection
            if scenario == "reparent":
                await db.execute("UPDATE bots SET parent_bot_id=$2 WHERE id=$1", allowed, other)
            elif scenario == "space":
                await db.execute(
                    "UPDATE spaces SET settings=settings||jsonb_build_object('allow_project_boards',false) WHERE id=$1",
                    space,
                )
            else:
                await db.execute("UPDATE bots SET instructions='Changed' WHERE id=$1", allowed)
                await db.execute("UPDATE bots SET instructions='' WHERE id=$1", allowed)
            assert await db.fetchval("SELECT cancel_requested_at FROM runs WHERE id=$1", claim.run)
            await work.commit()
        assert (
            await c.post(
                f"/api/spaces/{space}/tool-calls/{call['id']}/decision",
                json={"approved": True},
            )
        ).status_code == 409
        return
    if scenario == "cancel":
        (await c.post(f"/api/spaces/{space}/runs/{claim.run}/cancel")).raise_for_status()
        assert (await c.get(url)).json()["blocked"]
        assert not await claim_next(app_pool)
        return
    if scenario == "disable":
        (await c.put(board, json={"enabled": False, "cancelRuns": True})).raise_for_status()
        (await c.put(board, json={"enabled": True})).raise_for_status()
        assert (await c.get(url)).json()["blocked"]
        assert (
            await c.post(
                f"/api/spaces/{space}/tool-calls/{call['id']}/decision",
                json={"approved": True},
            )
        ).status_code == 409
        return
    (
        await c.post(
            f"/api/spaces/{space}/tool-calls/{call['id']}/decision", json={"approved": True}
        )
    ).raise_for_status()
    resumed = await claim_next(app_pool)
    assert resumed and resumed.run == claim.run
    gate = Governor(app_pool, resumed, BOARDS)
    await gate.prepare()
    approved = ToolCallRequest(
        str(claim.run),
        "publish",
        str(call["tool_id"]),
        tool,
        json.loads(call["arguments"]),
        True,
    )

    assert (
        await gate.invoke(replace(approved, arguments={"action": "done", "text": "Changed"}))
    ).is_error
    outcome = await gate.invoke(approved)
    if planning:
        assert outcome.is_error == (scenario == "invalid_target")
        assert len((await c.get(board)).json()["cards"]) == (2 if scenario == "plan" else 1)
        return
    assert not outcome.is_error, outcome
    shared = (await c.get(url)).json()
    assert shared["needsReview"] and shared["stage"] == "working"
    assert shared["comments"][0]["body"] == "Ready to inspect"
    async with resumed.begin(app_pool) as work:
        assert await current(work, await resumed.lock(work), BOARDS)
        assert not await gate.grants(work)
