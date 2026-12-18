from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.connectors import ConnectorBroker, ScreenPreviews, connector_routes
from drover.connectors.auth import ConnectorAuthentication
from drover.connectors.contracts import PairConnectorRequest
from drover.connectors.service import Connectors, PairedConnector
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import DEFAULT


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


class FixedAuthentication(Authentication):
    def __init__(self, identity: Identity) -> None:
        self._identity = identity

    async def require(self, request: Request) -> Identity:
        del request
        return self._identity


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
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','computer.handover','Hand over','Waits for a person.','{}',
           'handover','write','available',now(),now())""",
        seed.tool,
        seed.space,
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
            FixedAuthentication(identity),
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
    return paired, ConnectorAuthentication(pool, tickets).issue(paired.identity)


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
        token = pair.json()["accessToken"]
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
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    tickets = Tickets([Fernet.generate_key()])
    previews = ScreenPreviews()
    producer = ConnectorBroker(app_pool, ScreenPreviews())
    relay = ConnectorBroker(app_pool, previews)
    paired, issued = await _paired(app_pool, tickets, seed)
    identity = paired.identity
    token = issued["accessToken"]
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
    stored = await producer.wait_result(seed.space, seed.owner, job_id, timeout_seconds=0)
    assert stored is not None and stored.result == {"width": 1, "height": 1}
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
        hidden = await member.post(handback, json={"done": True})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="https://test"
    ) as owner:
        enabled = await owner.put(path, json={"enabled": True})
        settled = await owner.post(handback, json={"done": False, "note": "Could not sign in"})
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
