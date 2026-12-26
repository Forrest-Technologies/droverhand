from __future__ import annotations

import asyncio
import base64
import json
import socket
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fixed_authentication import FixedAuthentication
from starlette.responses import JSONResponse

from drover.accounts.credentials import Identity, Tickets
from drover.agents import ToolOutcome
from drover.connectors import ConnectorBroker, ScreenPreviews, connector_routes
from drover.connectors.auth import ACCESS_SECONDS, ConnectorAuthentication, ConnectorIdentity
from drover.connectors.broker import MAX_ACTIVE_JOBS, JobResult
from drover.connectors.contracts import (
    ConnectorBotsRequest,
    ConnectorFolder,
    ConnectorJobAssignment,
    ConnectorJobOutputRequest,
    ConnectorJobResultRequest,
    ConnectorRefreshRequest,
    ConnectorScreen,
    ConnectorStateRequest,
    PairConnectorRequest,
)
from drover.connectors.execution import ConnectorCall, ConnectorExecution
from drover.connectors.pictures import receive_picture, serve_pictures
from drover.connectors.service import Connectors, PairedConnector
from drover.data import DatabasePool
from drover.http import Boundary, Problem
from drover.policy import DEFAULT, Policy


@dataclass(frozen=True, slots=True)
class Seed:
    space: UUID
    owner: UUID
    other: UUID
    bot: UUID
    tool: UUID
    thread: UUID
    run: UUID
    call: UUID


async def _seed(database: asyncpg.Connection[Any]) -> Seed:
    seed = Seed(*(uuid4() for _ in range(8)))
    connection = uuid4()
    await database.executemany(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),true,$4,$5,false,false,false,0)""",
        [
            (seed.owner, "owner", "owner@connectors.test", uuid4().hex, uuid4().hex),
            (seed.other, "other", "other@connectors.test", uuid4().hex, uuid4().hex),
        ],
    )
    await database.executemany(
        "INSERT INTO user_profiles(user_id,display_name) VALUES($1,$2)",
        [(seed.owner, "Owner"), (seed.other, "Other")],
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Connectors',$2)",
        seed.space,
        f"connectors-{seed.space.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        [
            (uuid4(), seed.space, seed.owner, "owner"),
            (uuid4(), seed.space, seed.other, "member"),
        ],
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','test','ready')""",
        connection,
        seed.space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
           model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Helper','helper','','Help.',$3,'test','none','active',0,$4)""",
        seed.bot,
        seed.space,
        connection,
        seed.owner,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$2,0)""",
        seed.space,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','computer.handover','Hand over','Waits for a person.','{}',
           'handover','write','available',now(),now())""",
        seed.tool,
        seed.space,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                                    granted_by_user_id,is_direct)
           VALUES($1,$2,$3,'allow','current',$4,true)""",
        seed.space,
        seed.bot,
        seed.tool,
        seed.owner,
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        seed.thread,
        seed.space,
        seed.owner,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
           status,status_reason,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'waiting','awaiting_takeover',false,0,0)""",
        seed.run,
        seed.space,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
           arguments,status,is_error,started_at)
           VALUES($1,$2,$3,$4,$5,$6,'computer.handover','{}','pending_approval',false,now())""",
        seed.call,
        seed.space,
        seed.owner,
        seed.run,
        seed.thread,
        seed.tool,
    )
    return seed


async def _problem(_: Request, error: Problem) -> JSONResponse:
    return JSONResponse(
        {"status": error.status, "title": error.title or "Problem"},
        status_code=error.status,
        media_type="application/problem+json",
    )


def _app(
    pool: DatabasePool,
    tickets: Tickets,
    identity: Identity,
    previews: ScreenPreviews,
    broker: ConnectorBroker,
) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    app.add_exception_handler(Problem, _problem)  # type: ignore[arg-type]

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {"status": 400, "title": "Bad Request"},
            status_code=400,
            media_type="application/problem+json",
        )

    app.include_router(
        connector_routes(
            FixedAuthentication(identity, pool),
            pool,
            tickets,
            previews=previews,
            broker=broker,
        )
    )
    return app


async def _paired(
    pool: DatabasePool, tickets: Tickets, seed: Seed
) -> tuple[PairedConnector, dict[str, object]]:
    pairing = await Connectors(pool, DEFAULT).create_pairing(seed.space, seed.owner)
    paired = await Connectors(pool, DEFAULT).pair(
        PairConnectorRequest(
            code=pairing.code,
            name="Mac mini",
            platform="macos",
            version="1.0",
        )
    )
    await Connectors(pool, DEFAULT).update_state(
        paired.identity,
        ConnectorStateRequest(
            folders=[ConnectorFolder(name="Work", path="/work")],
            agents=["codex"],
            version="1.0",
            allowRoutines=True,
            allowShared=True,
            screen=ConnectorScreen(width=1280, height=720, platform="macos"),
        ),
    )
    return paired, ConnectorAuthentication(pool, tickets).issue(paired.identity)


async def test_connector_refresh_rotates_allows_a_retry_and_replay_revokes_credentials(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    paired, issued = await _paired(app_pool, tickets, seed)
    authentication = ConnectorAuthentication(app_pool, tickets)

    with pytest.raises(Problem) as malformed:
        await authentication.refresh(ConnectorRefreshRequest(refreshToken="not-a-ticket"))
    assert malformed.value.status == 401
    assert await database.fetchval("SELECT count(*) FROM connectors") == 1

    refresh = ConnectorRefreshRequest(refreshToken=str(issued["refreshToken"]))
    first, retried = await asyncio.gather(
        authentication.refresh(refresh),
        authentication.refresh(refresh),
    )
    first_identity = authentication._read(
        "connector.access", str(first["accessToken"]), ACCESS_SECONDS
    )
    assert first_identity is not None
    assert not await authentication._current(paired.identity)
    retried_identity = authentication._read(
        "connector.access", str(retried["accessToken"]), ACCESS_SECONDS
    )
    assert retried_identity == first_identity
    assert all(
        await asyncio.gather(
            authentication._current(first_identity),
            authentication._current(first_identity),
        )
    )
    second = await authentication.refresh(
        ConnectorRefreshRequest(refreshToken=str(first["refreshToken"]))
    )
    assert not await authentication._current(first_identity)
    second_identity = authentication._read(
        "connector.access", str(second["accessToken"]), ACCESS_SECONDS
    )
    assert second_identity is not None
    assert await authentication._current(second_identity)

    with pytest.raises(Problem) as replayed:
        await authentication.refresh(
            ConnectorRefreshRequest(refreshToken=str(first["refreshToken"]))
        )
    with pytest.raises(Problem) as revoked:
        await authentication.refresh(
            ConnectorRefreshRequest(refreshToken=str(second["refreshToken"]))
        )

    assert replayed.value.status == revoked.value.status == 401
    assert await database.fetchval("SELECT count(*) FROM connectors") == 1


async def test_pair_state_grants_revocation_and_abuse_are_tenant_safe(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    previews = ScreenPreviews()
    broker = ConnectorBroker(app_pool, previews)
    owner = Identity(seed.owner, uuid4(), "owner")
    other = Identity(seed.other, uuid4(), "other")
    owner_app = _app(app_pool, tickets, owner, previews, broker)
    other_app = _app(app_pool, tickets, other, previews, broker)

    owner_transport = httpx.ASGITransport(app=owner_app)
    async with httpx.AsyncClient(transport=owner_transport, base_url="https://test") as client:
        pairing = await client.post(f"/api/spaces/{seed.space}/connectors/pairing")
        assert pairing.status_code == 201
        pair = await client.post(
            "/api/connector/pair",
            json={
                "code": pairing.json()["code"],
                "name": "Mac mini",
                "platform": "macos",
            },
        )
        assert pair.status_code == 200
        refreshed = await client.post(
            "/api/connector/refresh", json={"refreshToken": pair.json()["refreshToken"]}
        )
        assert refreshed.status_code == 200 and refreshed.json()["accessToken"]
        token = refreshed.json()["accessToken"]
        connector_id = UUID(pair.json()["connectorId"])
        connector_headers = {"Authorization": f"Bearer {token}"}
        state = await client.put(
            "/api/connector/state",
            headers=connector_headers,
            json={
                "folders": [{"name": "Work", "path": "/work"}],
                "agents": ["codex"],
                "version": "1.1",
                "allowRoutines": False,
                "allowShared": False,
                "screen": {"width": 1280, "height": 720, "platform": "macos"},
            },
        )
        unknown = await client.put(
            f"/api/spaces/{seed.space}/connectors/{connector_id}/bots",
            json={"onlyChosenBots": True, "botIds": [str(uuid4())]},
        )
        chosen = await client.put(
            f"/api/spaces/{seed.space}/connectors/{connector_id}/bots",
            json={"onlyChosenBots": True, "botIds": [str(seed.bot)]},
        )
        listed = await client.get(f"/api/spaces/{seed.space}/connectors")
        malformed = await client.put(
            "/api/connector/state",
            headers=connector_headers,
            json={
                "folders": [],
                "agents": [],
                "version": None,
                "allowRoutines": "yes",
                "allowShared": False,
            },
        )
        removed = await client.delete(f"/api/spaces/{seed.space}/connectors/{connector_id}")
        revoked = await client.put(
            "/api/connector/state",
            headers=connector_headers,
            json={
                "folders": [],
                "agents": [],
                "version": None,
                "allowRoutines": False,
                "allowShared": False,
            },
        )

    assert state.status_code == 204
    assert unknown.status_code == 400
    assert chosen.status_code == 200 and chosen.json()["chosenBots"][0]["id"] == str(seed.bot)
    assert listed.json()[0]["folders"][0]["path"] == "/work"
    assert malformed.status_code == 400
    assert removed.status_code == 204
    assert revoked.status_code == 401
    assert await database.fetchval("SELECT count(*) FROM connectors") == 0

    other_transport = httpx.ASGITransport(app=other_app)
    async with httpx.AsyncClient(transport=other_transport, base_url="https://test") as client:
        assert (await client.get(f"/api/spaces/{seed.space}/connectors")).json() == []


async def test_job_lease_reclaim_result_preview_and_cross_user_denial(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    previews = ScreenPreviews()
    producer = ConnectorBroker(app_pool, ScreenPreviews())
    relay = ConnectorBroker(app_pool, previews)
    paired, issued = await _paired(app_pool, tickets, seed)
    identity = paired.identity
    token = issued["accessToken"]
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    job_id = await producer.queue(
        seed.space,
        seed.owner,
        identity.connector_id,
        seed.call,
        "screen_look",
        {"treeOnly": True},
        bot_id=seed.bot,
    )
    app = _app(
        app_pool,
        tickets,
        Identity(seed.owner, uuid4(), "owner"),
        previews,
        relay,
    )
    headers = {"Authorization": f"Bearer {token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        first = await client.post("/api/connector/jobs/claim", headers=headers)
        first_claim = UUID(first.json()["claimId"])
        await database.execute(
            "UPDATE connector_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=$1",
            job_id,
        )
        second = await client.post("/api/connector/jobs/claim", headers=headers)
        second_claim = UUID(second.json()["claimId"])
        stale = await client.post(
            f"/api/connector/jobs/{job_id}/heartbeat",
            headers=headers,
            json={"claimId": str(first_claim)},
        )
        alive = await client.post(
            f"/api/connector/jobs/{job_id}/heartbeat",
            headers=headers,
            json={"claimId": str(second_claim)},
        )
        assert alive.status_code == 200 and alive.json() == {"cancel": False}
        output = await client.post(
            f"/api/connector/jobs/{job_id}/output",
            headers=headers,
            json={"claimId": str(second_claim), "stream": "stdout", "text": "ready"},
        )
        assert output.status_code == 204
        png = b"\x89PNG\r\n\x1a\n" + b"preview"
        result = await client.post(
            f"/api/connector/jobs/{job_id}/result",
            headers=headers,
            json={
                "claimId": str(second_claim),
                "result": {"width": 1, "height": 1},
                "picture": base64.b64encode(png).decode(),
            },
        )
        preview = await client.get(f"/api/spaces/{seed.space}/connectors/screens/{seed.call}")

    assert first.status_code == 200 and first.json()["kind"] == "screen_tree"
    assert second.status_code == 200 and second_claim != first_claim
    assert stale.status_code == 409
    assert result.status_code == 204
    assert preview.content == png
    assert preview.headers["cache-control"] == "private, no-store"
    raw = await database.fetchval("SELECT result::text FROM connector_jobs WHERE id=$1", job_id)
    assert base64.b64encode(png).decode() not in raw
    with TemporaryDirectory() as directory:
        socket = Path(directory) / "p"
        monkeypatch.setenv("DROVER_PICTURE_SOCKET", str(socket))
        async with serve_pictures(previews):
            assert await receive_picture(seed.space, seed.other, seed.call, job_id) is None
            assert await receive_picture(uuid4(), seed.owner, seed.call, job_id) is None
            assert await receive_picture(seed.space, seed.owner, uuid4(), job_id) is None
            assert await receive_picture(seed.space, seed.owner, seed.call, uuid4()) is None
            stored = await producer.wait_result(seed.space, seed.owner, job_id, timeout_seconds=0)
            assert stored and stored.picture == png and "preview" not in repr(stored)
            previews.keep(seed.space, seed.owner, seed.call, b"next", job=uuid4())
            assert await receive_picture(seed.space, seed.owner, seed.call, job_id) is None
            previews.keep(seed.space, seed.owner, seed.call, png)
        assert not socket.exists()
    assert stored is not None and stored.result == {"width": 1, "height": 1}
    assert stored.output == (("stdout", "ready"),)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", job_id) == 0

    other_app = _app(
        app_pool,
        tickets,
        Identity(seed.other, uuid4(), "other"),
        previews,
        relay,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=other_app), base_url="https://test"
    ) as client:
        hidden = await client.get(f"/api/spaces/{seed.space}/connectors/screens/{seed.call}")
    assert hidden.status_code == 404
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as connector:
        assert (await connector.delete("/api/connector", headers=headers)).status_code == 204
        assert (await connector.delete("/api/connector", headers=headers)).status_code == 401


async def test_fast_use_and_handback_require_authority_and_settle_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    previews = ScreenPreviews()
    broker = ConnectorBroker(app_pool, previews)
    owner_app = _app(
        app_pool,
        tickets,
        Identity(seed.owner, uuid4(), "owner"),
        previews,
        broker,
    )
    other_app = _app(
        app_pool,
        tickets,
        Identity(seed.other, uuid4(), "other"),
        previews,
        broker,
    )
    path = f"/api/spaces/{seed.space}/decision-model/fast-computer-use"
    handback = f"/api/spaces/{seed.space}/tool-calls/{seed.call}/handback"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=other_app), base_url="https://test"
    ) as member:
        refused = await member.put(path, json={"enabled": True})
        takeover = handback.replace("/handback", "/takeover")
        assert (await member.post(takeover)).status_code in {403, 404}
        hidden = await member.post(handback, json={"done": True})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="https://test"
    ) as owner:
        enabled = await owner.put(path, json={"enabled": True})
        assert (await owner.post(takeover)).status_code == 200
        settled = await owner.post(handback, json={"done": False, "note": "Could not sign in"})
        assert (await owner.post(takeover)).status_code == 409
        replay = await owner.post(handback, json={"done": True})

    assert refused.status_code == 403
    assert hidden.status_code in {403, 404}
    assert enabled.status_code == 200 and enabled.json() == {"enabled": True}
    assert settled.status_code == 200 and settled.json()["id"] == str(seed.run)
    assert replay.status_code == 409
    call = await database.fetchrow(
        "SELECT status,result::text result,decided_by_user_id FROM tool_calls WHERE id=$1",
        seed.call,
    )
    assert call is not None and call["status"] == "denied"
    assert json.loads(call["result"])["said"] == "Could not sign in"
    assert call["decided_by_user_id"] == seed.owner
    assert (
        await database.fetchval("SELECT count(*) FROM run_events WHERE root_run_id=$1", seed.run)
        == 1
    )


async def test_job_output_is_entry_bounded_and_timeout_clears_all_buffers(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    paired, _ = await _paired(app_pool, tickets, seed)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    job = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    claimed = await broker.claim(paired.identity, wait_seconds=0)
    assert claimed is not None

    for _ in range(300):
        await broker.output(
            paired.identity,
            job,
            ConnectorJobOutputRequest(claimId=claimed.claimId, stream="stdout", text=""),
        )
    assert broker.take_output(job) == ([], False)

    for _ in range(300):
        await broker.output(
            paired.identity,
            job,
            ConnectorJobOutputRequest(claimId=claimed.claimId, stream="stdout", text="x"),
        )
    output, truncated = broker.take_output(job)
    assert len(output) <= 256
    assert truncated
    assert broker.take_output(job) == ([], False)

    await broker.output(
        paired.identity,
        job,
        ConnectorJobOutputRequest(claimId=claimed.claimId, stream="stderr", text="last"),
    )
    assert await broker.wait_result(seed.space, seed.owner, job, timeout_seconds=0) is None
    assert broker.take_output(job) == ([], False)


async def test_bot_grant_revocation_invalidates_fresh_and_expired_jobs(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    paired, _ = await _paired(app_pool, tickets, seed)
    service = Connectors(app_pool, DEFAULT)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    allowed = ConnectorBotsRequest(onlyChosenBots=True, botIds=[seed.bot])
    revoked = ConnectorBotsRequest(onlyChosenBots=True, botIds=[])
    await service.set_bots(seed.space, seed.owner, paired.identity.connector_id, allowed)

    fresh = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    await service.set_bots(seed.space, seed.owner, paired.identity.connector_id, revoked)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", fresh) == 0
    assert await broker.claim(paired.identity, wait_seconds=0) is None

    await service.set_bots(seed.space, seed.owner, paired.identity.connector_id, allowed)
    expired = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    assignment = await broker.claim(paired.identity, wait_seconds=0)
    assert assignment is not None and assignment.id == expired
    await database.execute(
        "UPDATE connector_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=$1",
        expired,
    )
    await service.set_bots(seed.space, seed.owner, paired.identity.connector_id, revoked)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", expired) == 0
    assert await broker.claim(paired.identity, wait_seconds=0) is None


async def test_claim_and_renewal_recheck_call_and_run_authority(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    paired, _ = await _paired(app_pool, tickets, seed)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    stale = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    await database.execute("UPDATE tool_calls SET status='completed' WHERE id=$1", seed.call)
    assert await broker.claim(paired.identity, wait_seconds=0) is None
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", stale) == 0

    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    active = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    assignment = await broker.claim(paired.identity, wait_seconds=0)
    assert assignment is not None and assignment.id == active
    await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", seed.run)
    assert await broker.heartbeat(paired.identity, active, assignment.claimId)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", active) == 0

    await database.execute("UPDATE runs SET cancel_requested_at=NULL WHERE id=$1", seed.run)
    revoked = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    revoked_assignment = await broker.claim(paired.identity, wait_seconds=0)
    assert revoked_assignment is not None
    await database.execute(
        "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2", seed.bot, seed.tool
    )
    assert await broker.heartbeat(paired.identity, revoked, revoked_assignment.claimId)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", revoked) == 0

    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                                    granted_by_user_id,is_direct)
           VALUES($1,$2,$3,'allow','current',$4,true)""",
        seed.space,
        seed.bot,
        seed.tool,
        seed.owner,
    )
    expired_lease = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "timeoutSeconds": 1},
        bot_id=seed.bot,
    )
    await database.execute(
        "UPDATE runs SET lease_expires_at=now()-interval '1 second' WHERE id=$1", seed.run
    )
    assert await broker.claim(paired.identity, wait_seconds=0) is None
    assert (
        await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", expired_lease)
        == 0
    )


# The reference writes the model's name into the row and reads either (RunContext.NewToolCallRow).
@pytest.mark.parametrize("stored", ["local.run", "local_run"])
async def test_authorized_local_call_runs_through_broker_without_holding_database(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, stored: str
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    paired, _ = await _paired(app_pool, tickets, seed)
    await Connectors(app_pool, DEFAULT).update_state(
        paired.identity,
        ConnectorStateRequest(
            folders=[ConnectorFolder(name="Work", path="/work")],
            agents=["codex"],
            version="1.1",
            allowRoutines=False,
            allowShared=False,
            screen=ConnectorScreen(width=1280, height=720, platform="macos"),
        ),
    )
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tools SET name='local.run' WHERE id=$1", seed.tool)
    await database.execute(
        "UPDATE tool_calls SET status='running',tool_name=$2 WHERE id=$1", seed.call, stored
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
           audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,$6)""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
        "folder",
    )
    execution = ConnectorExecution(app_pool, broker)
    pending = asyncio.create_task(
        execution.execute(
            ConnectorCall(
                space_id=seed.space,
                user_id=seed.owner,
                audience_user_id=seed.owner,
                run_id=seed.run,
                thread_id=seed.thread,
                bot_id=seed.bot,
                tool_call_id=seed.call,
                tool_name="local.run",
                arguments={"command": "printf hello", "computer": "Mac mini"},
            )
        )
    )
    for _ in range(100):
        if await database.fetchval("SELECT count(*) FROM connector_jobs"):
            break
        await asyncio.sleep(0.01)
    assignment = await broker.claim(paired.identity, wait_seconds=2)
    assert assignment is not None
    assert assignment.kind == "run"
    assert assignment.request == {
        "command": "printf hello",
        "folder": None,
        "timeoutSeconds": 60,
    }
    await broker.output(
        paired.identity,
        assignment.id,
        ConnectorJobOutputRequest(
            claimId=assignment.claimId,
            stream="stdout",
            text="hello",
        ),
    )
    await broker.result(
        paired.identity,
        assignment.id,
        ConnectorJobResultRequest(
            claimId=assignment.claimId,
            result={"exitCode": 0, "timedOut": False, "platform": "macos"},
        ),
    )
    assert not execution.answered
    outcome = await pending
    assert execution.answered
    assert not outcome.is_error
    assert outcome.result == {
        "computer": "Mac mini",
        "exit_code": 0,
        "stdout": "hello",
        "stderr": "",
        "platform": "macos",
    }


async def test_connector_capability_changes_cancel_jobs_before_claim_and_renewal(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    service = Connectors(app_pool, DEFAULT)
    paired, _ = await _paired(app_pool, tickets, seed)
    offered = ConnectorStateRequest(
        folders=[ConnectorFolder(name="Work", path="/work")],
        agents=["codex"],
        version="1.1",
        allowRoutines=True,
        allowShared=True,
        screen=ConnectorScreen(width=1280, height=720, platform="macos"),
    )
    await service.update_state(paired.identity, offered)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)

    restricted = ConnectorBroker(
        app_pool, ScreenPreviews(), Policy.resolve(overrides={"AllowLocalScreen": "false"})
    )
    queued = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "screen_look",
        {"window": "1"},
        bot_id=seed.bot,
    )
    assert await restricted.claim(paired.identity, wait_seconds=0) is None
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM connector_jobs WHERE id=$1)", queued
    )
    with pytest.raises(Problem) as disabled:
        await restricted.queue(
            seed.space,
            seed.owner,
            paired.identity.connector_id,
            seed.call,
            "screen_look",
            {"window": "1"},
            bot_id=seed.bot,
        )
    assert disabled.value.status == 403
    stale_folder = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "true", "folder": "Work", "timeoutSeconds": 1},
        bot_id=seed.bot,
        unattended=True,
    )
    await service.update_state(
        paired.identity,
        offered.model_copy(update={"folders": [ConnectorFolder(name="Other", path="/other")]}),
    )
    assert (
        await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", stale_folder)
        == 0
    )
    assert await broker.claim(paired.identity, wait_seconds=0) is None

    await service.update_state(paired.identity, offered)
    active_screen = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "screen_look",
        {"run": seed.run.hex, "conversation": seed.thread.hex, "window": "main"},
        bot_id=seed.bot,
        shared=True,
    )
    assignment = await broker.claim(paired.identity, wait_seconds=0)
    assert assignment is not None
    await service.update_state(
        paired.identity,
        offered.model_copy(update={"screen": None}),
    )
    assert (
        await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", active_screen)
        == 0
    )
    assert await broker.heartbeat(paired.identity, active_screen, assignment.claimId)


async def test_result_poll_does_not_hide_queued_job_from_claim(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.data import TenantWork

    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    job = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "screen_look",
        {"treeOnly": True},
        bot_id=seed.bot,
    )
    commit = TenantWork.commit
    checked = False

    async def before_commit(work: TenantWork) -> None:
        nonlocal checked
        if not checked:
            # Reproduce the claim query in a second connection while the poll is still open.
            visible = await database.fetchval(
                """SELECT id FROM connector_jobs WHERE id=$1 AND status='queued'
                   FOR UPDATE SKIP LOCKED""",
                job,
            )
            assert visible == job
            checked = True
        await commit(work)

    monkeypatch.setattr(TenantWork, "commit", before_commit)
    assert await broker.wait_result(seed.space, seed.owner, job, timeout_seconds=0) is None
    assert checked


async def test_connector_wakes_cross_independent_listeners_without_broadcasting(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_calls SET status='running' WHERE id=$1", seed.call)
    worker_pool = DatabasePool(app_pool.raw_pool)
    producer = ConnectorBroker(worker_pool, ScreenPreviews())
    relay = ConnectorBroker(app_pool, ScreenPreviews())
    connector = paired.identity.connector_id
    async with (
        app_pool.job_wakes.listen(connector, remote=True) as queued,
        app_pool.job_wakes.listen(uuid4(), remote=True) as unrelated,
    ):
        job = await producer.queue(
            seed.space,
            seed.owner,
            connector,
            seed.call,
            "screen_look",
            {"treeOnly": True},
            bot_id=seed.bot,
        )
        await asyncio.wait_for(queued.wait(), 2)
        assert not unrelated.is_set()
        assignment = await relay.claim(paired.identity, wait_seconds=0)
        assert assignment is not None
        async with worker_pool.job_wakes.listen(job, remote=True) as done:
            await relay.result(
                paired.identity,
                job,
                ConnectorJobResultRequest(claimId=assignment.claimId, result={"tree": "ready"}),
            )
            await asyncio.wait_for(done.wait(), 2)
            assert not unrelated.is_set()
            result = await producer.wait_result(seed.space, seed.owner, job, timeout_seconds=0)
            assert result is not None and result.result == {"tree": "ready"}
    assert app_pool.raw_pool.get_idle_size() == app_pool.raw_pool.get_size()


async def test_admin_can_hand_back_only_visible_screen_and_notifies_run_owner(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.runs.signals import Notifications

    seed = await _seed(database)
    previews = ScreenPreviews()
    app = _app(
        app_pool,
        Tickets([Fernet.generate_key()]),
        Identity(seed.other, uuid4(), "other"),
        previews,
        ConnectorBroker(app_pool, previews),
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{seed.call}/handback"
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client,
        Notifications(app_pool).user(seed.space, seed.owner) as signals,
    ):
        await database.execute("UPDATE memberships SET role='admin' WHERE user_id=$1", seed.other)
        assert (await client.post(path, json={"done": True})).status_code == 404
        await database.execute(
            "UPDATE threads SET audience_user_id=sys.everyone() WHERE id=$1", seed.thread
        )
        await database.execute(
            "UPDATE tool_calls SET audience_user_id=sys.everyone() WHERE id=$1", seed.call
        )
        await database.execute("UPDATE memberships SET role='member' WHERE user_id=$1", seed.other)
        assert (await client.post(path, json={"done": True})).status_code == 403
        await database.execute("UPDATE memberships SET role='admin' WHERE user_id=$1", seed.other)
        for personal in ("computer.ask_secret", "local_run", "local.browser"):
            await database.execute(
                "UPDATE tool_calls SET tool_name=$2 WHERE id=$1", seed.call, personal
            )
            assert (await client.post(path, json={"done": True})).status_code == 403
        await database.execute(
            "UPDATE tool_calls SET tool_name='computer.handover' WHERE id=$1", seed.call
        )
        returned = await client.post(path, json={"done": True})
        assert returned.status_code == 200
        signal = await asyncio.wait_for(signals.get(), 3)
        assert (signal.kind, signal.threadId, signal.runId) == (
            "thread.changed",
            seed.thread,
            seed.run,
        )
    assert (
        await database.fetchval(
            """SELECT count(*) FROM audit_log WHERE action='sandbox.handed_back'
           AND actor_id=$1 AND target_id=$2 AND data='{"outcome":"done"}'::jsonb""",
            seed.other,
            seed.bot,
        )
        == 1
    )


@pytest.mark.parametrize("tree_only", [True, False])
async def test_screen_look_delivers_pixels_only_for_picture_requests(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tree_only: bool
) -> None:
    seed = await _seed(database)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tools SET name='local.look' WHERE id=$1", seed.tool)
    await database.execute(
        "UPDATE tool_calls SET status='running',tool_name='local_look' WHERE id=$1", seed.call
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
           audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,'screen')""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    call = ConnectorCall(
        seed.space,
        seed.owner,
        seed.owner,
        seed.run,
        seed.thread,
        seed.bot,
        seed.call,
        "local.look",
        {"window": "7", "treeOnly": tree_only},
    )
    pending = asyncio.create_task(ConnectorExecution(app_pool, broker).execute(call))
    assignment = await broker.claim(paired.identity, wait_seconds=5)
    assert assignment is not None
    assert assignment.kind == ("screen_tree" if tree_only else "screen_look")
    assert isinstance(assignment.request, dict)
    assert assignment.request["conversation"] == seed.thread.hex
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    await broker.result(
        paired.identity,
        assignment.id,
        ConnectorJobResultRequest(
            claimId=assignment.claimId,
            result={"window": "7", "tree": "Mail", "width": 1, "height": 1},
            picture=png,
        ),
    )
    outcome = await pending
    assert not outcome.is_error
    assert outcome.picture == (None if tree_only else (png, "image/png"))
    assert isinstance(outcome.result, dict) and outcome.result["tree"] == "Mail"
    assert "picture" not in outcome.result


async def _claimable(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    seed: Seed,
    *,
    tool: str = "local.run",
) -> PairedConnector:
    """A paired computer whose jobs for the seeded call may be claimed."""
    paired, _ = await _paired(pool, Tickets([Fernet.generate_key()]), seed)
    await Connectors(pool, DEFAULT).update_state(
        paired.identity,
        ConnectorStateRequest(
            folders=[ConnectorFolder(name="Work", path="/work")],
            agents=["codex"],
            version="1.1",
            allowRoutines=True,
            allowShared=True,
            screen=ConnectorScreen(width=1280, height=720, platform="macos"),
        ),
    )
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='test',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tools SET name=$2 WHERE id=$1", seed.tool, tool)
    await database.execute(
        "UPDATE tool_calls SET status='running',tool_name=$2 WHERE id=$1", seed.call, tool
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
           audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,'folder')""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    return paired


async def _lapse(database: asyncpg.Connection[Any], job: UUID) -> None:
    await database.execute(
        "UPDATE connector_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=$1", job
    )


@pytest.mark.parametrize(
    ("kind", "tool", "again"),
    [
        ("run", "local.run", False),
        ("agent", "local.agent", False),
        ("write_file", "local.write_file", False),
        ("read_file", "local.read_file", True),
        ("list_files", "local.list_files", True),
    ],
)
async def test_only_a_job_that_reads_is_handed_out_again_when_its_claim_runs_out(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, kind: str, tool: str, again: bool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed, tool=tool)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    job = await broker.queue(
        seed.space, seed.owner, paired.identity.connector_id, seed.call, kind, {}, bot_id=seed.bot
    )
    first = await broker.claim(paired.identity, wait_seconds=0)
    assert first is not None and first.id == job
    await _lapse(database, job)
    second = await broker.claim(paired.identity, wait_seconds=0)
    assert (second is not None) is again
    # The caller is told at once that nothing came back, rather than waiting its time out.
    left = await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", job)
    assert left == int(again)


async def test_a_command_is_waited_for_as_long_as_it_may_run(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())

    def start(seconds: int, policy: Policy = DEFAULT) -> asyncio.Task[ToolOutcome]:
        call = ConnectorCall(
            seed.space,
            seed.owner,
            seed.owner,
            seed.run,
            seed.thread,
            seed.bot,
            seed.call,
            "local.run",
            {"command": "make", "timeout_seconds": seconds},
            wait_seconds=0.2,
        )
        return asyncio.create_task(ConnectorExecution(app_pool, broker, policy).execute(call))

    running = start(300)
    job = await broker.claim(paired.identity, wait_seconds=5)
    assert job is not None and isinstance(job.request, dict)
    assert job.request["timeoutSeconds"] == 300
    await asyncio.sleep(0.5)
    assert not running.done()
    await broker.result(
        paired.identity,
        job.id,
        ConnectorJobResultRequest(claimId=job.claimId, result={"exitCode": 0}),
    )
    assert not (await asyncio.wait_for(running, 5)).is_error

    # A computer that never took the job, or stopped renewing it, is not waited for that long.
    for taken in (False, True):
        lost = start(300)
        if taken:
            held = await broker.claim(paired.identity, wait_seconds=5)
            assert held is not None
            await _lapse(database, held.id)
        outcome = await asyncio.wait_for(lost, 15)
        assert outcome.is_error and "in time" in str(outcome.result)

    capped = start(300, Policy.resolve(overrides={"MaxSandboxCommandSeconds": "90"}))
    job = await broker.claim(paired.identity, wait_seconds=5)
    assert job is not None and isinstance(job.request, dict)
    assert job.request["timeoutSeconds"] == 90
    capped.cancel()
    await asyncio.gather(capped, return_exceptions=True)


async def test_a_command_taken_late_has_its_whole_time(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    now, asked = 1000.0, 0

    def clock() -> float:
        nonlocal asked
        asked += 1
        return now

    monkeypatch.setattr("drover.connectors.broker.monotonic", clock)
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    job = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "run",
        {"command": "make", "timeoutSeconds": 300},
        bot_id=seed.bot,
    )
    waiting = asyncio.create_task(
        broker.wait_result(seed.space, seed.owner, job, timeout_seconds=120, running_seconds=360)
    )

    async def look() -> None:
        """Return once the waiting call has looked at its job, and gone on waiting."""
        before = asked
        while asked == before:
            app_pool.job_wakes.wake(job)
            await asyncio.sleep(0.01)

    async with asyncio.timeout(10):
        await look()
        now = 1029.0
        assert await broker.claim(paired.identity, wait_seconds=0) is not None
        await look()
        now = 1388.0
        await look()
        await look()
        now = 1390.0
        assert await waiting is None


async def test_output_of_a_computer_that_vanished_makes_room_for_others(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("drover.connectors.broker.monotonic", lambda: clock[0])
    monkeypatch.setattr("drover.connectors.broker._MAX_OUTPUT_ENTRIES_TOTAL", 2)
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())

    async def claim() -> ConnectorJobAssignment:
        await broker.queue(
            seed.space,
            seed.owner,
            paired.identity.connector_id,
            seed.call,
            "run",
            {"command": "true", "timeoutSeconds": 1},
            bot_id=seed.bot,
        )
        job = await broker.claim(paired.identity, wait_seconds=0)
        assert job is not None
        return job

    async def say(job: ConnectorJobAssignment, text: str) -> None:
        request = ConnectorJobOutputRequest(claimId=job.claimId, stream="stdout", text=text)
        await broker.output(paired.identity, job.id, request)

    vanished, alive = await claim(), await claim()
    await say(vanished, "lost")
    await say(alive, "one")
    clock[0] += 44
    assert not await broker.heartbeat(paired.identity, alive.id, alive.claimId)
    clock[0] += 2
    await say(alive, "two")
    assert broker.take_output(vanished.id) == ([], False)
    assert broker.take_output(alive.id) == ([("stdout", "one"), ("stdout", "two")], False)


async def test_a_poll_that_dropped_takes_no_job(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    tickets = Tickets([Fernet.generate_key()])
    token = ConnectorAuthentication(app_pool, tickets).issue(paired.identity)["accessToken"]
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    app = _app(app_pool, tickets, Identity(seed.owner, uuid4(), "owner"), ScreenPreviews(), broker)
    server = uvicorn.Server(
        uvicorn.Config(Boundary(app), lifespan="off", ws="none", log_config=None)
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:  # noqa: ASYNC110 - the server has no event to wait on.
                    await asyncio.sleep(0.01)
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(
                (
                    "POST /api/connector/jobs/claim HTTP/1.1\r\nHost: test\r\n"
                    f"Authorization: Bearer {token}\r\nContent-Length: 0\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            await asyncio.sleep(0.5)
            writer.close()
            await writer.wait_closed()
            await asyncio.sleep(0.2)
            job = await broker.queue(
                seed.space,
                seed.owner,
                paired.identity.connector_id,
                seed.call,
                "run",
                {},
                bot_id=seed.bot,
            )
            await asyncio.sleep(0.5)
            status = await database.fetchval("SELECT status FROM connector_jobs WHERE id=$1", job)
            assert status == "queued"
        finally:
            server.should_exit = True
            await serving


async def test_a_job_claimed_as_the_poll_dropped_is_queued_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    job = await broker.queue(
        seed.space, seed.owner, paired.identity.connector_id, seed.call, "run", {}, bot_id=seed.bot
    )
    answers = iter([False, True])

    async def disconnected() -> bool:
        return next(answers)

    assert await broker.claim(paired.identity, wait_seconds=0, disconnected=disconnected) is None
    row = await database.fetchrow(
        "SELECT status,claim_id,lease_expires_at FROM connector_jobs WHERE id=$1", job
    )
    assert row is not None and tuple(row) == ("queued", None, None)
    again = await broker.claim(paired.identity, wait_seconds=0)
    assert again is not None and again.id == job


async def test_a_claim_the_computer_gave_up_unseen_takes_no_job(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())

    async def queue() -> UUID:
        connector = paired.identity.connector_id
        return await broker.queue(
            seed.space, seed.owner, connector, seed.call, "run", {}, bot_id=seed.bot
        )

    # No answer to `disconnected` tells that the first one is gone, as behind a proxy.
    earlier = asyncio.create_task(broker.claim(paired.identity, wait_seconds=2))
    await asyncio.sleep(0.3)
    later = asyncio.create_task(broker.claim(paired.identity, wait_seconds=2))
    await asyncio.sleep(0.3)
    first = await queue()
    claimed = await later
    assert claimed is not None and claimed.id == first
    # The earlier one takes none while the computer works either, and is not answered early.
    second = await queue()
    await asyncio.sleep(0.3)
    assert not earlier.done()
    assert await earlier is None
    claimed = await broker.claim(paired.identity, wait_seconds=0)
    assert claimed is not None and claimed.id == second


async def test_a_job_an_earlier_claim_was_taking_goes_to_the_newer_one(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    job = await broker.queue(
        seed.space, seed.owner, paired.identity.connector_id, seed.call, "run", {}, bot_id=seed.bot
    )
    take = broker._try_claim
    taken, go_on = asyncio.Event(), asyncio.Event()

    async def slowly(identity: ConnectorIdentity) -> ConnectorJobAssignment | None:
        claimed = await take(identity)
        if not taken.is_set():
            taken.set()
            await go_on.wait()
        return claimed

    monkeypatch.setattr(broker, "_try_claim", slowly)
    async with asyncio.timeout(10):
        earlier = asyncio.create_task(broker.claim(paired.identity, wait_seconds=5))
        await taken.wait()
        later = asyncio.create_task(broker.claim(paired.identity, wait_seconds=5))
        await asyncio.sleep(0.3)
        go_on.set()
        assert await earlier is None
        claimed = await later
    assert claimed is not None and claimed.id == job


async def test_a_computer_that_takes_no_job_is_given_up_on_after_thirty_seconds(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    now, asked = 1000.0, 0

    def clock() -> float:
        nonlocal asked
        asked += 1
        return now

    monkeypatch.setattr("drover.connectors.broker.monotonic", clock)
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())

    async def queue() -> UUID:
        connector = paired.identity.connector_id
        return await broker.queue(
            seed.space, seed.owner, connector, seed.call, "run", {}, bot_id=seed.bot
        )

    def wait(job: UUID) -> asyncio.Task[JobResult | None]:
        return asyncio.create_task(
            broker.wait_result(seed.space, seed.owner, job, timeout_seconds=120)
        )

    async def look(job: UUID) -> None:
        before = asked
        while asked == before:
            app_pool.job_wakes.wake(job)
            await asyncio.sleep(0.01)

    async with asyncio.timeout(10):
        # A computer that does one job at a time is waited for while it is busy with another.
        busy = await queue()
        held = await broker.claim(paired.identity, wait_seconds=0)
        assert held is not None and held.id == busy
        job = await queue()
        waiting = wait(job)
        await look(job)
        now += 60
        await look(job)
        await look(job)
        assert not waiting.done()
        await broker.result(
            paired.identity, busy, ConnectorJobResultRequest(claimId=held.claimId, result={})
        )
        now += 29
        await look(job)
        await look(job)
        assert not waiting.done()
        # Nothing holds it up any more, and it still leaves the job alone.
        now += 2
        await look(job)
        assert await waiting is None
        # One that took the job and went away is not waited for either.
        gone = await queue()
        waiting = wait(gone)
        await look(gone)
        assert await broker.claim(paired.identity, wait_seconds=0) is not None
        await look(gone)
        await look(gone)
        assert not waiting.done()
        await _lapse(database, gone)
        await look(gone)
        assert await waiting is None
    # An answer that is there already is never thrown away with the job.
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id<>$1", busy) == 0


async def test_an_answer_does_not_hold_its_job_while_it_waits_for_the_computers_row(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    connector = paired.identity.connector_id
    job = await broker.queue(
        seed.space, seed.owner, connector, seed.call, "run", {}, bot_id=seed.bot
    )
    held = await broker.claim(paired.identity, wait_seconds=0)
    assert held is not None
    await database.execute(
        "UPDATE connectors SET last_seen_at=now()-interval '30 seconds' WHERE id=$1", connector
    )
    # A heartbeat, a state change and a claim lock the computer first and then its jobs.
    async with database.transaction():
        await database.execute("SELECT 1 FROM connectors WHERE id=$1 FOR UPDATE", connector)
        answer = asyncio.create_task(
            broker.result(
                paired.identity, job, ConnectorJobResultRequest(claimId=held.claimId, result={})
            )
        )
        for _ in range(500):
            if await database.fetchval(
                """SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING(pid)
                    WHERE NOT l.granted AND a.datname=current_database()"""
            ):
                break
            await asyncio.sleep(0.01)
        await database.execute("SELECT 1 FROM connector_jobs WHERE id=$1 FOR UPDATE NOWAIT", job)
    await asyncio.wait_for(answer, 5)
    done = await broker.wait_result(seed.space, seed.owner, job, timeout_seconds=1)
    assert done is not None and not done.is_error


@pytest.mark.parametrize("way", ["stopped sharing", "removed", "another bot", "no folder"])
async def test_a_call_ends_as_soon_as_its_computer_may_no_longer_do_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, way: str
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    connector = paired.identity.connector_id
    service = Connectors(app_pool, DEFAULT)
    browser = way == "stopped sharing"
    if browser:
        await database.execute("UPDATE connectors SET platform='browser' WHERE id=$1", connector)
    kind = "browser" if browser else "run"
    # The change comes from another process, so only the database can tell the waiting one.
    broker = ConnectorBroker(DatabasePool(app_pool.raw_pool), ScreenPreviews())
    waiting = asyncio.create_task(
        broker.ask(
            seed.space,
            seed.owner,
            connector,
            seed.call,
            kind,
            {"action": "read", "tab": 7} if browser else {"command": "make"},
            bot_id=seed.bot,
            timeout_seconds=60,
        )
    )
    for _ in range(500):
        if await database.fetchval("SELECT count(*) FROM connector_jobs"):
            break
        await asyncio.sleep(0.01)
    if way == "removed":
        assert await service.remove(seed.space, seed.owner, connector)
    elif way == "another bot":
        await service.set_bots(
            seed.space, seed.owner, connector, ConnectorBotsRequest(onlyChosenBots=True, botIds=[])
        )
    else:
        await service.update_state(
            paired.identity,
            ConnectorStateRequest(
                folders=[], agents=[], version="1.0", allowRoutines=False, allowShared=False
            ),
        )
    # The poll that stands in for a lost wake comes after five seconds.
    assert await asyncio.wait_for(waiting, 2) is None


async def test_a_job_is_queued_only_for_a_chosen_bot_and_a_computer_with_room(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed)
    connector = paired.identity.connector_id
    broker = ConnectorBroker(app_pool, ScreenPreviews())

    async def queue(bot: UUID | None) -> UUID:
        return await broker.queue(
            seed.space, seed.owner, connector, seed.call, "run", {}, bot_id=bot
        )

    await Connectors(app_pool, DEFAULT).set_bots(
        seed.space,
        seed.owner,
        connector,
        ConnectorBotsRequest(onlyChosenBots=True, botIds=[seed.bot]),
    )
    for stranger in (None, uuid4()):
        with pytest.raises(Problem) as refused:
            await queue(stranger)
        assert refused.value.status == 403
    for _ in range(MAX_ACTIVE_JOBS):
        await queue(seed.bot)
    with pytest.raises(Problem) as full:
        await queue(seed.bot)
    assert full.value.status == 409 and "busy" in full.value.title
    assert await database.fetchval("SELECT count(*) FROM connector_jobs") == MAX_ACTIVE_JOBS


async def test_only_a_handoff_waits_for_a_person_at_the_browser(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    paired = await _claimable(database, app_pool, seed, tool="local.browser")
    await database.execute(
        "UPDATE connectors SET platform='browser' WHERE id=$1", paired.identity.connector_id
    )
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    asked: list[dict[str, Any]] = []

    async def ask(*_: object, **limits: Any) -> JobResult:
        asked.append(limits)
        return JobResult({}, False, False)

    monkeypatch.setattr(broker, "ask", ask)
    for arguments in ({"action": "handoff", "find": "Password"}, {"action": "read"}):
        await ConnectorExecution(app_pool, broker).execute(
            ConnectorCall(
                seed.space,
                seed.owner,
                seed.owner,
                seed.run,
                seed.thread,
                seed.bot,
                seed.call,
                "local.browser",
                {**arguments, "tab": 7},
            )
        )
    handoff, read = (item["running_seconds"] for item in asked)
    # The add-on ends the handoff itself after five minutes, and says how it went.
    assert handoff > 300 and read == 0
