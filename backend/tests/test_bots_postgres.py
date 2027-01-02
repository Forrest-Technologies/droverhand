from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fixed_authentication import FixedAuthentication
from starlette.responses import Response

from drover.accounts.credentials import Identity
from drover.bots import bot_routes
from drover.bots.contracts import CreateBotRequest, ToolGrantChange
from drover.bots.looks import look_routes
from drover.bots.service import Access, BotProblem, Bots
from drover.catalog import builtins
from drover.data import DatabasePool
from drover.files.settings import FileSettings
from drover.http import Boundary, Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.sandboxes.routes import sandbox_routes
from drover.schedules import schedule_routes
from drover.vault import Vault


@dataclass(frozen=True, slots=True)
class Seed:
    space_id: UUID
    owner_id: UUID
    member_id: UUID
    connection_id: UUID
    builtin_tool_id: UUID
    connected_tool_id: UUID


async def _seed(database: asyncpg.Connection[Any]) -> Seed:
    seed = Seed(uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    tool_connection_id = uuid4()
    await database.executemany(
        """
        INSERT INTO users (
            id, user_name, normalized_user_name, email, normalized_email, email_confirmed,
            security_stamp, concurrency_stamp, phone_number_confirmed, two_factor_enabled,
            lockout_enabled, access_failed_count)
        VALUES (
            $1, $2::varchar, upper($2::varchar), $3::varchar, upper($3::varchar), true,
            $4, $5, false, false, false, 0)
        """,
        [
            (seed.owner_id, "owner", "owner@example.test", uuid4().hex, uuid4().hex),
            (seed.member_id, "member", "member@example.test", uuid4().hex, uuid4().hex),
        ],
    )
    await database.execute(
        "INSERT INTO spaces (id, kind, name, slug) VALUES ($1,'shared','Bots',$2)",
        seed.space_id,
        f"bots-{seed.space_id.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships (id, space_id, user_id, role) VALUES ($1,$2,$3,$4)",
        [
            (uuid4(), seed.space_id, seed.owner_id, "owner"),
            (uuid4(), seed.space_id, seed.member_id, "member"),
        ],
    )
    await database.execute(
        """
        INSERT INTO model_connections
            (id, space_id, name, kind, auth_kind, credential_scope, default_model, status)
        VALUES ($1,$2,'Primary','openai','none','space','test-model','ready')
        """,
        seed.connection_id,
        seed.space_id,
    )
    await database.execute(
        """
        INSERT INTO tool_connections
            (id, space_id, name, slug, url, transport, auth_kind, credential_scope,
             trust, status, protocol_mode)
        VALUES
            ($1,$2,'Connected','connected','https://tools.example.test','streamable_http',
             'none','space','trusted','ready','automatic')
        """,
        tool_connection_id,
        seed.space_id,
    )
    builtin = next(item for item in builtins() if item.defaultAllow and not item.alwaysAsks)
    await database.executemany(
        """
        INSERT INTO tools
            (id, space_id, source_kind, tool_connection_id, name, title, description,
             input_schema, definition_hash, sensitivity, state, first_seen_at, last_seen_at)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9,$10,'available',now(),now())
        """,
        [
            (
                seed.builtin_tool_id,
                seed.space_id,
                "builtin",
                None,
                builtin.name,
                builtin.title,
                builtin.description,
                json.dumps(builtin.inputSchema),
                builtin.definitionHash,
                builtin.sensitivity.lower(),
            ),
            (
                seed.connected_tool_id,
                seed.space_id,
                "mcp",
                tool_connection_id,
                "connected.read",
                "Connected read",
                "Reads from the connected service.",
                "{}",
                "connected-hash",
                "read",
            ),
        ],
    )
    return seed


def _app(pool: DatabasePool, identity: Identity) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    app.add_middleware(Boundary)
    app.add_exception_handler(Problem, problem_reply)
    auth = FixedAuthentication(identity, pool)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, error: RequestValidationError) -> Response:
        del error
        return problem_reply(request, Problem(400))

    app.include_router(bot_routes(auth, pool))
    app.include_router(schedule_routes(auth, pool))
    return app


def _request(seed: Seed, name: str, request_id: UUID | None = None) -> CreateBotRequest:
    return CreateBotRequest(
        name=name,
        instructions="Answer briefly.",
        modelConnectionId=seed.connection_id,
        model=None,
        requestId=request_id,
    )


async def test_create_is_idempotent_under_concurrency_and_handles_are_unique(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    bots = Bots(app_pool)
    access = Access(seed.space_id, seed.owner_id)
    request_id = uuid4()

    first, replay = await asyncio.gather(
        bots.create(access, _request(seed, "Writer", request_id)),
        bots.create(access, _request(seed, "Changed on retry", request_id)),
    )
    second = await bots.create(access, _request(seed, "Writer"))

    assert first.id == replay.id
    assert first.name == replay.name
    assert second.id != first.id
    assert {first.handle, second.handle} == {"writer", "writer-2"}
    assert first.id.version == 8
    assert second.id.version == 7
    assert len(await bots.list_bots(access)) == 2
    restricted = Bots(app_pool, Policy.load({"Drover__Policy__Rules__MaxBotsPerSpace": "2"}))
    assert (await restricted.create(access, _request(seed, "Writer", request_id))).id == first.id
    with pytest.raises(BotProblem, match="at most 2"):
        await restricted.create(access, _request(seed, "Third"))
    with pytest.raises(BotProblem, match="at most 2"):
        await restricted.duplicate(access, first.id)


async def test_child_grants_obey_builtin_ceiling_but_connected_grants_are_direct(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    bots = Bots(app_pool)
    access = Access(seed.space_id, seed.owner_id)
    parent = await bots.create(access, _request(seed, "Parent"))
    await bots.set_grants(
        access,
        parent.id,
        [ToolGrantChange(toolId=seed.builtin_tool_id, grant="ask")],
    )
    child_request = _request(seed, "Child").model_copy(update={"parentBotId": parent.id})
    child = await bots.create(access, child_request)

    tools = await bots.list_tools(access, child.id)
    assert tools is not None
    builtin = next(tool for tool in tools if tool.toolId == seed.builtin_tool_id)
    assert builtin.grant == "ask"
    assert builtin.ceiling == "ask"
    assert builtin.ceilingBotName == "Parent"

    with pytest.raises(BotProblem) as conflict:
        await bots.set_grants(
            access,
            child.id,
            [ToolGrantChange(toolId=seed.builtin_tool_id, grant="allow")],
        )
    assert conflict.value.status == 409

    connected = await bots.set_grants(
        access,
        child.id,
        [ToolGrantChange(toolId=seed.connected_tool_id, grant="allow")],
    )
    assert connected is not None
    assert connected[0].grant == "allow"
    assert connected[0].ceiling == "allow"
    direct = await database.fetchval(
        "SELECT is_direct FROM tool_grants WHERE bot_id=$1 AND tool_id=$2",
        child.id,
        seed.connected_tool_id,
    )
    assert direct is True


async def test_route_roles_crud_and_atomic_batch_validation(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    owner = Identity(seed.owner_id, uuid4(), "owner-stamp")
    member = Identity(seed.member_id, uuid4(), "member-stamp")
    owner_transport = httpx.ASGITransport(app=_app(app_pool, owner))
    member_transport = httpx.ASGITransport(app=_app(app_pool, member))
    path = f"/api/spaces/{seed.space_id}/bots"
    body = {
        "name": "Helper",
        "instructions": "Help.",
        "modelConnectionId": str(seed.connection_id),
        "model": None,
    }
    async with (
        httpx.AsyncClient(transport=owner_transport, base_url="https://test") as owner_client,
        httpx.AsyncClient(transport=member_transport, base_url="https://test") as member_client,
    ):
        refused = await member_client.post(path, json=body)
        created = await owner_client.post(path, json=body)
        bot_id = UUID(created.json()["id"])
        visible = await member_client.get(path)
        paused = await owner_client.post(f"{path}/{bot_id}/pause")
        invalid_batch = await owner_client.put(
            f"{path}/{bot_id}/tools",
            json={
                "grants": [
                    {"toolId": str(seed.builtin_tool_id), "grant": "ask"},
                    {"toolId": str(seed.builtin_tool_id), "grant": "allow"},
                ]
            },
        )

    assert refused.status_code == 403
    assert created.status_code == 201
    assert created.headers["location"].endswith(str(bot_id))
    assert visible.status_code == 200
    assert visible.json()[0]["id"] == str(bot_id)
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert invalid_batch.status_code == 400
    effect = await database.fetchval(
        "SELECT effect FROM tool_grants WHERE bot_id=$1 AND tool_id=$2",
        bot_id,
        seed.builtin_tool_id,
    )
    assert effect == "allow"


async def test_bot_tools_show_the_definition_last_accepted_as_v1_describes_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    owner = Identity(seed.owner_id, uuid4(), "owner-stamp")
    schema = '{"type":"object","properties":{"q":{"type":"string"}}}'
    accepted = {"title": None, "description": "Search notes", "inputSchema": schema}
    transport = httpx.ASGITransport(app=_app(app_pool, owner))
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        path = f"/api/spaces/{seed.space_id}/bots"
        created = await client.post(
            path,
            json={
                "name": "Helper",
                "instructions": "Help.",
                "modelConnectionId": str(seed.connection_id),
                "model": None,
            },
        )
        hinted = {**accepted, "serverHint": "read_only"}
        # The .NET server wrote its own casing, and no hint. The upgrade leaves those rows alone.
        upgraded = {f"{key[0].upper()}{key[1:]}": value for key, value in accepted.items()}
        for snapshot, shown in ((hinted, hinted), (accepted, accepted), (upgraded, accepted)):
            await database.execute(
                "UPDATE tools SET reviewed_definition=$2::jsonb WHERE id=$1",
                seed.connected_tool_id,
                json.dumps(snapshot),
            )
            listed = await client.get(f"{path}/{created.json()['id']}/tools")
            assert listed.status_code == 200
            reviewed = {item["toolId"]: item["reviewed"] for item in listed.json()}
            assert reviewed[str(seed.connected_tool_id)] == shown
            assert reviewed[str(seed.builtin_tool_id)] is None


async def test_duplicate_move_and_remove_preserve_tree_invariants(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    bots = Bots(app_pool)
    access = Access(seed.space_id, seed.owner_id)
    parent = await bots.create(access, _request(seed, "Parent"))
    child = await bots.create(
        access,
        _request(seed, "Child").model_copy(update={"parentBotId": parent.id}),
    )

    copy = await bots.duplicate(access, child.id)
    assert copy is not None
    assert copy.name == "Child copy"
    assert copy.parentBotId is None
    assert copy.depth == 0

    with pytest.raises(BotProblem, match="cannot go beneath"):
        await bots.move(access, parent.id, child.id)

    moved = await bots.move(access, child.id, None)
    assert moved is not None
    assert moved.parentBotId is None
    assert moved.depth == 0
    assert await bots.move(access, child.id, None) == moved

    kept = await bots.create(
        access,
        _request(seed, "Kept").model_copy(update={"parentBotId": parent.id}),
    )
    with pytest.raises(BotProblem, match="Choose whether"):
        await bots.remove(access, parent.id, None)
    assert await bots.remove(access, parent.id, "keep")
    kept_now = await bots.detail(access, kept.id)
    assert kept_now is not None
    assert kept_now.parentBotId is None
    assert kept_now.depth == 0
    assert await bots.get(access, parent.id) is None


async def test_production_http_bot_editor_routes_match_contracts(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database)
    owner = Identity(seed.owner_id, uuid4(), "owner-stamp")
    member = Identity(seed.member_id, uuid4(), "member-stamp")
    root = f"/api/spaces/{seed.space_id}/bots"
    app = _app(app_pool, owner)
    auth = FixedAuthentication(owner, app_pool)
    app.include_router(
        sandbox_routes(auth, app_pool, Vault([secrets.token_bytes(32)]), None, DEFAULT)
    )
    app.include_router(look_routes(auth, app_pool, FileSettings(tmp_path), DEFAULT, None))
    owner_transport = httpx.ASGITransport(app=app)
    member_transport = httpx.ASGITransport(app=_app(app_pool, member))
    async with (
        httpx.AsyncClient(transport=owner_transport, base_url="https://test") as owner_client,
        httpx.AsyncClient(transport=member_transport, base_url="https://test") as member_client,
    ):
        created = await owner_client.post(
            f"{root}/", json={"name": "Editor", "instructions": "Work safely."}
        )
        assert created.status_code == 201
        bot_id = UUID(created.json()["id"])
        assert created.json()["modelConnectionId"] == str(seed.connection_id)

        child = await owner_client.post(
            root,
            json={
                "name": "Child",
                "instructions": "Help.",
                "modelConnectionId": str(seed.connection_id),
                "parentBotId": str(bot_id),
            },
        )
        assert child.status_code == 201
        child_id = UUID(child.json()["id"])

        visible = await member_client.get(f"{root}/{bot_id}")
        definition_for_member = await member_client.get(f"{root}/{bot_id}/definition")
        definition = await owner_client.get(f"{root}/{bot_id}/definition")
        changed = await owner_client.put(
            f"{root}/{bot_id}/definition",
            json={"name": "Editor renamed", "descriptionForBots": "Coordinates work."},
        )
        assert visible.status_code == 200
        assert definition_for_member.status_code == 403
        assert definition.status_code == 200
        assert "simliFaceId" not in definition.json()
        assert "maxJudgedChecks" not in definition.json()["runLimits"]
        options = await owner_client.get(f"{root}/{bot_id}/sandbox/options")
        assert options.json()["networks"] == ["off", "allowlist", "open"]
        assert options.json()["desktop"] and not options.json()["available"]
        looks = await owner_client.get(f"{root}/{bot_id}/look/options")
        assert [item["displayName"] for item in looks.json()["providers"]] == [
            "Venice",
            "OpenAI",
            "Google Gemini",
            "Compatible endpoint",
            "xAI",
        ]
        assert changed.status_code == 200
        assert changed.json()["name"] == "Editor renamed"
        assert changed.json()["descriptionForBots"] == "Coordinates work."

        paused = await owner_client.post(f"{root}/{bot_id}/pause")
        resumed = await owner_client.post(f"{root}/{bot_id}/resume")
        copied = await owner_client.post(f"{root}/{bot_id}/duplicate")
        assert paused.status_code == 200 and paused.json()["status"] == "paused"
        assert resumed.status_code == 200 and resumed.json()["status"] == "active"
        assert copied.status_code == 201
        assert copied.headers["location"].endswith("/definition")

        tools = await owner_client.get(f"{root}/{bot_id}/tools")
        missing_grant = await owner_client.put(
            f"{root}/{bot_id}/tools/{seed.connected_tool_id}", json={}
        )
        granted = await owner_client.put(
            f"{root}/{bot_id}/tools/{seed.connected_tool_id}", json={"grant": "allow"}
        )
        batch = await owner_client.put(
            f"{root}/{bot_id}/tools",
            json={"grants": [{"toolId": str(seed.connected_tool_id), "grant": "allow"}]},
        )
        assert batch.status_code == 200
        empty_batch = await owner_client.put(f"{root}/{bot_id}/tools", json={})
        await owner_client.put(
            f"{root}/{bot_id}/tools/{seed.builtin_tool_id}", json={"grant": "ask"}
        )
        above_ceiling = await owner_client.put(
            f"{root}/{child_id}/tools/{seed.builtin_tool_id}", json={"grant": "allow"}
        )
        assert tools.status_code == 200
        listed = {item["name"]: item for item in tools.json()}
        assert set(listed) == {
            t.name
            for t in builtins(boards=DEFAULT.enabled("AllowProjectBoards"))
            if t.name != "local.pilot"
        } | {"connected.read"}
        assert listed["connected.read"]["toolId"] == str(seed.connected_tool_id)
        assert str(seed.builtin_tool_id) in {item["toolId"] for item in listed.values()}
        assert listed["local.browser"]["grant"] == "off"
        assert missing_grant.status_code == 400
        assert missing_grant.json()["title"] == "Set a tool to off, ask, or allow."
        assert granted.status_code == 200 and granted.json()["grant"] == "allow"
        assert empty_batch.status_code == 400
        assert above_ceiling.status_code == 409

        initiative = await member_client.get(f"{root}/{bot_id}/initiative?zone=UTC")
        initiative_body = {
            "level": "draft",
            "sources": ["conversations", "notes"],
            "quietHours": {"start": "21:00", "end": "07:00", "timeZone": "UTC"},
            "briefTime": "08:00",
            "dailyBudget": {"tokens": 1000},
            "actAfterUntrusted": "ask",
            "mutedTopics": [],
            "kinds": {"morningBrief": True, "headsUp": True, "readyDraft": True},
            "dreamApply": "review",
            "changeFeeds": [],
        }
        initiative_set = await member_client.put(
            f"{root}/{bot_id}/initiative", json=initiative_body
        )
        initiative_paused = await member_client.put(
            f"{root}/{bot_id}/initiative/pause",
            json={"paused": True, "timeZone": "UTC"},
        )
        initiative_invalid = await member_client.put(
            f"{root}/{bot_id}/initiative", json={**initiative_body, "level": "invalid"}
        )
        assert initiative.status_code == 200
        assert initiative.json()["spend"]["cost"] == 0
        assert initiative_set.status_code == 200
        assert initiative_set.json()["level"] == "draft"
        assert initiative_paused.status_code == 200
        assert initiative_paused.json()["pausedUntil"] is not None
        assert initiative_invalid.status_code == 400

        moved = await owner_client.put(f"{root}/{child_id}/parent", json={})
        assert moved.status_code == 200 and moved.json()["parentBotId"] is None
        dependent = await owner_client.post(
            root,
            json={
                "name": "Dependent",
                "instructions": "Depend.",
                "modelConnectionId": str(seed.connection_id),
                "parentBotId": str(bot_id),
            },
        )
        dependent_id = UUID(dependent.json()["id"])
        invalid_delete = await owner_client.delete(f"{root}/{bot_id}/?beneath=other")
        needs_choice = await owner_client.delete(f"{root}/{bot_id}/")
        removed = await owner_client.delete(f"{root}/{bot_id}/?beneath=keep")
        deleted = await owner_client.get(f"{root}/{bot_id}")
        kept = await owner_client.get(f"{root}/{dependent_id}/definition")
        removed_again = await owner_client.delete(f"{root}/{bot_id}/")
        assert invalid_delete.status_code == 400
        assert needs_choice.status_code == 400
        assert removed.status_code == 204
        assert deleted.status_code == 404
        assert kept.status_code == 200 and kept.json()["parentBotId"] is None
        assert removed_again.status_code == 404

        missing = uuid4()
        assert (await owner_client.get(f"{root}/{missing}")).status_code == 404
        assert (await owner_client.get(f"{root}/{missing}/definition")).status_code == 404
        assert (await owner_client.get(f"{root}/{missing}/tools")).status_code == 404
        assert (await member_client.get(f"{root}/{missing}/initiative")).status_code == 404


async def test_character_survives_legacy_edits_and_reloads_in_crew(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    root = f"/api/spaces/{seed.space_id}/bots"

    def client_for(user: UUID) -> httpx.AsyncClient:
        app = _app(app_pool, Identity(user, uuid4(), "stamp"))
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test")

    async with client_for(seed.owner_id) as owner, client_for(seed.member_id) as member:
        created = await owner.post(root, json={"name": "Scout", "instructions": "Report."})
        assert created.status_code == 201
        assert "character" not in created.json()["avatar"]
        path = f"{root}/{created.json()['id']}/definition"
        look = {"family": "fox", "color": "jade", "expression": "wink", "tilt": "left"}
        avatar = {"emoji": None, "fileId": None, "character": look}
        assert (await member.put(path, json={"avatar": avatar})).status_code == 403
        for field in [*look, "unexpected"]:
            invalid = {**avatar, "character": {**look, field: "unknown"}}
            assert (await owner.put(path, json={"avatar": invalid})).status_code == 400

        changed = await owner.put(path, json={"avatar": avatar, "talkingAvatarId": "face2"})
        assert changed.status_code == 200
        assert changed.json()["avatar"]["character"] == look
        await owner.put(path, json={"instructions": "Write a report."})
        legacy = await owner.put(path, json={"avatar": {"fileId": None, "emoji": "S"}})
        assert legacy.status_code == 200
        assert legacy.json()["avatar"]["liveFace"]
        assert legacy.json()["talkingAvatarId"] == "face2"
        assert (await owner.get(path)).json()["avatar"]["character"] == look
        rows = (await member.get(root)).json()
        assert next(row for row in rows if row["id"] == created.json()["id"])["avatar"] == {
            **legacy.json()["avatar"],
            "character": look,
            "emoji": "S",
        }
        reset = await owner.put(path, json={"avatar": {**avatar, "character": None}})
        assert reset.status_code == 200
        assert "character" not in (await owner.get(path)).json()["avatar"]


async def test_bot_pins_are_personal_stable_and_follow_the_bot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    bots = Bots(app_pool)
    owner = Access(seed.space_id, seed.owner_id)
    first = await bots.create(owner, _request(seed, "Writer"))
    second = await bots.create(owner, _request(seed, "Helper"))
    app = _app(app_pool, Identity(seed.member_id, uuid4(), "stamp"))
    root = f"/api/spaces/{seed.space_id}/bots"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as member:

        async def pin(bot: UUID, pinned: bool = True) -> httpx.Response:
            return await member.put(f"{root}/{bot}/pin", json={"pinned": pinned})

        assert (await pin(uuid4())).status_code == 404
        stamp = (await pin(first.id)).json()["pinnedAt"]
        assert stamp
        assert (await pin(second.id)).json()["pinnedAt"] != stamp
        assert (await pin(first.id)).json()["pinnedAt"] == stamp
        assert (await member.get(f"{root}/{first.id}")).json()["pinnedAt"] == stamp
        assert (await member.get(root)).json()[1]["pinnedAt"] == stamp
        assert all(bot.pinnedAt is None for bot in await bots.list_bots(owner))
        assert (await pin(first.id, False)).json() == {"pinnedAt": None}
        assert (await pin(first.id, False)).status_code == 200
        assert "pinnedAt" not in (await member.get(root)).json()[1]
        assert await bots.remove(owner, second.id, None)
        assert (await pin(second.id)).status_code == 404
        assert len((await member.get(root)).json()) == 1
