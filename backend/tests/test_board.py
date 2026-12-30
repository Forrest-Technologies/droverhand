"""Exercise the board through the same authenticated transport as project members."""

import asyncio
import secrets
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy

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
        assert (await client.get("board")).status_code == 404
        pref = f"https://localhost{url}/board-preference"
        assert not (await client.get("")).json()["showProjectBoards"]
        assert (await client.put("board", json={"enabled": True})).status_code == 403
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        assert (await client.get("")).json()["showProjectBoards"]
        (await client.put("board", json={"enabled": True})).raise_for_status()
        client.headers["authorization"] = bearer
        assert not (await client.get("")).json()["showProjectBoards"]
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        assert (await client.get("")).json()["showProjectBoards"]
        (await client.put(pref, json={"enabled": False})).raise_for_status()
        hidden = (await client.get("")).json()
        assert not hidden["showProjectBoards"] and hidden["boardEnabled"]
        (await client.put(pref, json={"enabled": True})).raise_for_status()
        yield client


def edit(card: dict[str, object], **changes: object) -> dict[str, object]:
    return {k: v for k, v in card.items() if k not in {"number", "comments", "more"}} | changes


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
        {"stage": "done"},
        {"title": "  "},
        {"title": "bad\x00text"},
        {"summary": "Hidden"},
    ]:
        assert (await c.put(path, json=edit(card, **invalid))).status_code == 400
    change = edit(card, memberId=board["members"][0]["id"], blocked="Awaiting logs")
    blocked = (await c.put(path, json=change)).raise_for_status().json()
    assert (await c.put(path, json=change)).status_code == 409
    assert (await c.put(path, json=edit(blocked, stage="ready"))).status_code == 409
    cleared = (await c.put(path, json=edit(blocked, blocked=""))).raise_for_status().json()
    comment = (
        (await c.post(path + "/comments", json={"body": "Logs arrived"}))
        .raise_for_status()
        .json()["comments"][0]
    )
    assert comment["author"] == "Member" and comment["body"] == "Logs arrived"
    assert (await c.get(path, params={"before": comment["id"]})).json()["comments"] == []
    done = (
        (await c.put(path, json=edit(cleared, stage="done", summary="Verified")))
        .raise_for_status()
        .json()
    )
    assert done["summary"] == "Verified"
    assert (await c.put(path, json=edit(done, stage="ready"))).status_code == 409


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
    assert (await c.put(path, json=edit(child, stage="ready"))).status_code == 409
    parent_path = f"board/cards/{parent}"
    assert (
        await c.put(parent_path, json=edit(cards[parent - 1], stage="dropped"))
    ).status_code == 409
    (
        await c.put(parent_path, json=edit(cards[parent - 1], stage="done", summary="Checked"))
    ).raise_for_status()
    (await c.put(path, json=edit(child, stage="ready"))).raise_for_status()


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
        (
            await c.put(f"/api/spaces/{space}/projects/board-preference", json={"enabled": True})
        ).raise_for_status()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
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


async def test_assignment_uses_active_project_bots(app_pool: DatabasePool) -> None:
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
        (await c.put(projects + "/board-preference", json={"enabled": True})).raise_for_status()
        board = f"{projects}/{project}/board"
        (await c.put(board, json={"enabled": True})).raise_for_status()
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
