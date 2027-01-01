"""API coverage for personal work and waiting decisions (issue #407)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from fixed_authentication import FixedAuthentication
from test_runs_postgres import Seed, _add_waiting_call, _seed
from test_schedules_postgres import _app

from drover.accounts.credentials import Identity, Tickets
from drover.approvals import approval_routes
from drover.connectors.routes import connector_routes
from drover.data import DatabasePool
from drover.files.settings import FileSettings
from drover.policy import DEFAULT
from drover.runs.routes import run_routes
from drover.threads.routes import thread_routes
from drover.worker.commands import command_routes

_OPEN_ITEMS = "/me/initiative/activity?view=open"
_WAITING_ROOTS = "/runs?waitingForMe=true"
_WAITING_CALLS = "/runs/waiting"


def _client(pool: DatabasePool, user: UUID, files: Path) -> httpx.AsyncClient:
    identity = Identity(user, uuid4(), "stamp")
    auth = FixedAuthentication(identity, pool)
    app = _app(pool, identity)
    app.include_router(run_routes(auth, pool))
    app.include_router(command_routes(auth, pool))
    app.include_router(approval_routes(auth, pool, DEFAULT))
    app.include_router(connector_routes(auth, pool, Tickets([Fernet.generate_key()])))
    app.include_router(thread_routes(auth, pool, FileSettings(files), DEFAULT))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test")


async def _read(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    reply = await client.get(path)
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


async def _approval(database: asyncpg.Connection[Any], seed: Seed) -> UUID:
    tool, call = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,definition_hash,
           sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','crew.add','Sample approval','','test','write','available',now(),now())""",
        tool,
        seed.space_id,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
           arguments,status,is_error,started_at)
           VALUES($1,$2,$3,$4,$5,$6,'crew.add','{"name":"Sample"}','pending_approval',false,now())""",
        call,
        seed.space_id,
        seed.user_id,
        seed.run_id,
        seed.thread_id,
        tool,
    )
    await database.execute(
        "UPDATE runs SET status_reason='awaiting_approval',waiting_since=now() WHERE id=$1",
        seed.run_id,
    )
    return call


async def _item(
    database: asyncpg.Connection[Any],
    space: UUID,
    user: UUID,
    message: UUID | None,
) -> UUID:
    item = uuid4()
    evidence = (
        {"source": "conversation", "ref": f"message:{message}"} if message else {"source": "person"}
    )
    await database.execute(
        """INSERT INTO awareness_items(id,space_id,audience_user_id,kind,title,state,evidence)
           VALUES($1,$2,$3,'promise','A private work item','waiting',$4::jsonb)""",
        item,
        space,
        user,
        json.dumps([evidence]),
    )
    return item


async def test_two_waiting_calls_are_decided_individually_even_without_an_open_item(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database, status="waiting")
    approval = await _approval(database, seed)
    takeover = await _add_waiting_call(database, seed)
    prefix = f"/api/spaces/{seed.space_id}"
    decision = f"{prefix}/tool-calls/{approval}/decision"
    screen = f"{prefix}/tool-calls/{takeover}"

    async with _client(app_pool, seed.user_id, tmp_path) as client:
        assert (await _read(client, prefix + _OPEN_ITEMS))["items"] == []
        waiting = await _read(client, prefix + _WAITING_CALLS)
        assert {call["id"]: call["kind"] for call in waiting["calls"]} == {
            str(approval): "approval",
            str(takeover): "takeover",
        }
        assert len(waiting["calls"]) == 2 and waiting["next"] is None
        for call in waiting["calls"]:
            assert call["rootRunId"] == str(seed.run_id)
            assert call["threadId"] == str(seed.thread_id)
        [root] = (await _read(client, prefix + _WAITING_ROOTS))["runs"]
        assert root["id"] == str(seed.run_id) and root["waitingForCaller"] is True

        message: UUID = await database.fetchval(
            "SELECT trigger_message_id FROM runs WHERE id=$1", seed.run_id
        )
        item = await _item(database, seed.space_id, seed.user_id, message)
        [opened] = (await _read(client, prefix + _OPEN_ITEMS))["items"]
        assert opened["id"] == str(item)
        assert opened["sources"] == [
            {"label": "Open message", "threadId": str(seed.thread_id), "messageId": str(message)}
        ]
        thread = await client.get(f"{prefix}/threads/{seed.thread_id}/messages")
        assert thread.status_code == 200, thread.text
        assert any(entry["id"] == str(message) for entry in thread.json())
        assert (await _read(client, prefix + _WAITING_CALLS)) == waiting

        policy = await _read(client, prefix + "/approvals")
        assert set(policy) == {"level", "locked", "available", "inForce"}
        denied = await client.post(decision, json={"approved": False})
        assert denied.status_code == 200, denied.text
        assert denied.json()["id"] == str(seed.run_id)
        assert (await client.post(decision, json={"approved": False})).status_code == 409
        [remaining] = (await _read(client, prefix + _WAITING_CALLS))["calls"]
        assert remaining["id"] == str(takeover)
        assert (await _read(client, prefix + _WAITING_ROOTS))["runs"] == [root]

        reply = await client.post(screen + "/decision", json={"approved": False})
        assert reply.status_code == 409, reply.text
        handback = await client.post(screen + "/handback", json={"done": False})
        assert handback.status_code == 200, handback.text
        assert (await _read(client, prefix + _WAITING_CALLS))["calls"] == []
        assert (await _read(client, prefix + _WAITING_ROOTS))["runs"] == []
        assert (await _read(client, prefix + _OPEN_ITEMS))["items"] == [opened]
        assert (await _read(client, prefix + "/approvals")) == policy

    rows = await database.fetch(
        "SELECT id,status,decided_by_user_id FROM tool_calls WHERE run_id=$1", seed.run_id
    )
    assert {row["id"]: (row["status"], row["decided_by_user_id"]) for row in rows} == {
        approval: ("denied", seed.user_id),
        takeover: ("denied", seed.user_id),
    }


async def test_private_items_and_waiting_calls_follow_the_viewer_and_space(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database, status="waiting")
    call = await _approval(database, seed)
    other_space = uuid4()
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Other work','other-work')",
        other_space,
    )
    await database.executemany(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        [
            (uuid4(), other_space, seed.user_id, "member"),
            (uuid4(), other_space, seed.other_user_id, "owner"),
        ],
    )
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE space_id=$1 AND user_id=$2",
        seed.space_id,
        seed.other_user_id,
    )
    message: UUID = await database.fetchval(
        "SELECT trigger_message_id FROM runs WHERE id=$1", seed.run_id
    )
    own_item = await _item(database, seed.space_id, seed.user_id, message)
    other_item = await _item(database, other_space, seed.other_user_id, None)
    item_with_stale_source = await _item(database, other_space, seed.user_id, message)
    first, second = f"/api/spaces/{seed.space_id}", f"/api/spaces/{other_space}"

    async with (
        _client(app_pool, seed.user_id, tmp_path) as principal,
        _client(app_pool, seed.other_user_id, tmp_path) as other,
    ):
        [first_item] = (await _read(principal, first + _OPEN_ITEMS))["items"]
        assert first_item["id"] == str(own_item)
        assert first_item["sources"][0]["messageId"] == str(message)
        assert (await _read(other, first + _OPEN_ITEMS))["items"] == []
        [second_item] = (await _read(other, second + _OPEN_ITEMS))["items"]
        assert second_item["id"] == str(other_item)

        [stale] = (await _read(principal, second + _OPEN_ITEMS))["items"]
        assert stale["id"] == str(item_with_stale_source)
        assert stale["sources"] == [
            {"label": "Source no longer available", "threadId": None, "messageId": None}
        ]

        assert (await _read(other, first + _WAITING_CALLS))["calls"] == []
        assert (await _read(other, first + _WAITING_ROOTS))["runs"] == []
        # An admin can read a run summary without gaining access to its conversation or call.
        summary = await _read(other, f"{first}/runs/{seed.run_id}")
        assert summary["id"] == str(seed.run_id)
        assert (await other.get(f"{first}/threads/{seed.thread_id}/messages")).status_code == 404
        assert (await _read(principal, second + _WAITING_CALLS))["calls"] == []
        for client, prefix in ((other, first), (principal, second)):
            denied = await client.post(
                f"{prefix}/tool-calls/{call}/decision", json={"approved": False}
            )
            assert denied.status_code == 404, denied.text

    assert await database.fetchval("SELECT status FROM tool_calls WHERE id=$1", call) == (
        "pending_approval"
    )


async def test_decision_requires_membership_after_the_waiting_list_was_read(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database, status="waiting")
    call = await _approval(database, seed)
    prefix = f"/api/spaces/{seed.space_id}"

    async with _client(app_pool, seed.user_id, tmp_path) as client:
        [listed] = (await _read(client, prefix + _WAITING_CALLS))["calls"]
        assert listed["id"] == str(call)
        # Keep an owner in the space when the listed principal loses membership.
        await database.execute(
            "UPDATE memberships SET role='owner' WHERE space_id=$1 AND user_id=$2",
            seed.space_id,
            seed.other_user_id,
        )
        await database.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", seed.space_id, seed.user_id
        )
        assert (await client.get(prefix + _WAITING_CALLS)).status_code == 404
        reply = await client.post(
            f"{prefix}/tool-calls/{listed['id']}/decision", json={"approved": False}
        )
        assert reply.status_code == 404, reply.text

    row = await database.fetchrow(
        "SELECT status, decided_by_user_id FROM tool_calls WHERE id=$1", call
    )
    assert row is not None
    assert row["status"] == "pending_approval" and row["decided_by_user_id"] is None
