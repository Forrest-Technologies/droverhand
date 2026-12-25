from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fixed_authentication import FixedAuthentication
from starlette.responses import JSONResponse

from drover.accounts.credentials import Identity, Tickets
from drover.bots.contracts import CreateBotRequest
from drover.bots.service import Access as BotAccess
from drover.bots.service import Bots
from drover.data import DatabasePool
from drover.http import Problem
from drover.memory import memory_routes
from drover.memory.service import Access, MemoryPlans, MemoryProblem


@dataclass(frozen=True, slots=True)
class Seed:
    space_id: UUID
    owner_id: UUID
    member_id: UUID
    connection_id: UUID
    bot_id: UUID


async def _seed(database: asyncpg.Connection[Any], pool: DatabasePool) -> Seed:
    space_id, owner_id, member_id, connection_id = uuid4(), uuid4(), uuid4(), uuid4()
    await database.executemany(
        """
        INSERT INTO users (
            id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
            security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,
            lockout_enabled,access_failed_count)
        VALUES ($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),
                true,$4,$5,false,false,false,0)
        """,
        [
            (owner_id, "owner", "owner@memory.test", uuid4().hex, uuid4().hex),
            (member_id, "member", "member@memory.test", uuid4().hex, uuid4().hex),
        ],
    )
    await database.execute(
        "INSERT INTO spaces (id,kind,name,slug) VALUES ($1,'shared','Memory',$2)",
        space_id,
        f"memory-{space_id.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships (id,space_id,user_id,role) VALUES ($1,$2,$3,$4)",
        [
            (uuid4(), space_id, owner_id, "owner"),
            (uuid4(), space_id, member_id, "member"),
        ],
    )
    await database.execute(
        """
        INSERT INTO model_connections
            (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
        VALUES ($1,$2,'Primary','openai','none','space','test-model','ready')
        """,
        connection_id,
        space_id,
    )
    bot = await Bots(pool).create(
        BotAccess(space_id, owner_id),
        CreateBotRequest(
            name="Memory Bot",
            instructions="Remember useful facts.",
            modelConnectionId=connection_id,
        ),
    )
    await database.execute(
        "UPDATE bots SET memory_settings=$1::jsonb WHERE id=$2",
        json.dumps({"enabled": True}),
        bot.id,
    )
    return Seed(space_id, owner_id, member_id, connection_id, bot.id)


async def _problem_handler(_: Request, problem: Problem) -> JSONResponse:
    return JSONResponse({"title": problem.title}, status_code=problem.status)


def _app(pool: DatabasePool, user_id: UUID, tickets: Tickets) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(Problem, _problem_handler)  # type: ignore[arg-type]
    app.include_router(
        memory_routes(FixedAuthentication(Identity(user_id, uuid4(), "stamp"), pool), pool, tickets)
    )
    return app


async def test_member_memory_is_private_flattened_and_undo_is_scoped(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    owner = httpx.ASGITransport(app=_app(app_pool, seed.owner_id, tickets))
    member = httpx.ASGITransport(app=_app(app_pool, seed.member_id, tickets))
    path = f"/api/spaces/{seed.space_id}/bots/{seed.bot_id}/memory"
    async with (
        httpx.AsyncClient(transport=owner, base_url="https://test") as owner_client,
        httpx.AsyncClient(transport=member, base_url="https://test") as member_client,
    ):
        created = await member_client.post(
            f"{path}/notes", json={"text": "  first\n\tprivate\u200b fact  "}
        )
        note_id = UUID(created.json()["id"])
        owner_list = await owner_client.get(path)
        member_list = await member_client.get(path)
        edit_path = f"{path}/notes/{note_id}"
        assert (await owner_client.put(edit_path, json={"text": "wrong user"})).status_code == 404
        edited = await member_client.put(edit_path, json={"text": "changed fact"})
        assert edited.status_code == 200 and edited.json()["text"] == "changed fact"
        stale = await member_client.post(
            f"{path}/notes/{note_id}/forget", json={"text": "something else"}
        )
        transient = await member_client.post(path + "/notes", json={"text": "transient"})
        forgotten = await member_client.post(
            path + "/notes/" + transient.json()["id"] + "/forget", json={"text": "transient"}
        )
        assert forgotten.status_code == 200 and forgotten.json()["undo"]
        removed = await member_client.delete(f"{path}/notes/{note_id}")
        foreign_restore = await owner_client.post(
            f"{path}/notes/restore", json={"undo": removed.json()["undo"]}
        )
        restored = await member_client.post(
            f"{path}/notes/restore", json={"undo": removed.json()["undo"]}
        )
        replay = await member_client.post(
            f"{path}/notes/restore", json={"undo": removed.json()["undo"]}
        )
        tampered = await member_client.post(
            f"{path}/notes/restore", json={"undo": removed.json()["undo"] + "x"}
        )

    assert created.status_code == 201
    assert created.json()["text"] == "first private fact"
    assert owner_list.json()["notes"] == []
    assert member_list.json()["notes"][0]["id"] == str(note_id)
    assert stale.status_code == 409
    assert removed.status_code == 200
    assert foreign_restore.status_code == 400
    assert restored.status_code == 200
    assert replay.status_code == 200
    assert tampered.status_code == 400


async def test_memory_origin_history_and_off_still_allows_removal(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, app_pool)
    thread_id, message_id, note_id = uuid4(), uuid4(), uuid4()
    await database.execute(
        """
        INSERT INTO threads
            (id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,is_main)
        VALUES ($1,$2,$3,$4,$3,'Private','chat',true)
        """,
        thread_id,
        seed.space_id,
        seed.member_id,
        seed.bot_id,
    )
    await database.execute(
        """
        INSERT INTO memories
            (id,space_id,audience_user_id,bot_id,text,written_by_bot_id,
             source_thread_id,source_message_id,tainted)
        VALUES ($1,$2,$3,$4,'From history',$4,$5,$6,true)
        """,
        note_id,
        seed.space_id,
        seed.member_id,
        seed.bot_id,
        thread_id,
        message_id,
    )
    await database.execute(
        "UPDATE bots SET memory_settings=$1::jsonb WHERE id=$2",
        json.dumps({"enabled": False}),
        seed.bot_id,
    )
    transport = httpx.ASGITransport(
        app=_app(app_pool, seed.member_id, Tickets([Fernet.generate_key()]))
    )
    path = f"/api/spaces/{seed.space_id}/bots/{seed.bot_id}/memory"
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        listed = await client.get(path)
        await database.execute("UPDATE threads SET archived_at=now() WHERE id=$1", thread_id)
        archived = await client.get(path)
        refused = await client.post(f"{path}/notes", json={"text": "new"})
        removed = await client.delete(f"{path}/notes/{note_id}")

    note = listed.json()["notes"][0]
    assert listed.json()["enabled"] is False
    assert note["writtenBy"] == "bot"
    assert note["origin"] == {
        "threadId": str(thread_id),
        "messageId": str(message_id),
        "isMain": True,
    }
    # The note stays, without a way into a conversation the person put away.
    assert archived.json()["notes"] == [{**note, "origin": None}]
    assert refused.status_code == 400
    assert removed.status_code == 200


async def test_note_limit_is_atomic_under_concurrent_writes(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, app_pool)
    await database.execute(
        "UPDATE bots SET memory_settings=$1::jsonb WHERE id=$2",
        json.dumps({"enabled": True, "max_notes_characters": 5}),
        seed.bot_id,
    )
    service = MemoryPlans(app_pool)
    access = Access(seed.space_id, seed.member_id)
    results = await asyncio.gather(
        service.add_note(access, seed.bot_id, "four"),
        service.add_note(access, seed.bot_id, "also"),
        return_exceptions=True,
    )

    assert sum(not isinstance(item, BaseException) for item in results) == 1
    problem = next(item for item in results if isinstance(item, MemoryProblem))
    assert problem.status == 400
    assert (
        await database.fetchval("SELECT count(*) FROM memories WHERE bot_id=$1", seed.bot_id) == 1
    )

    # A person over a limit that was lowered can still shorten a note, and not lengthen it.
    await database.execute(
        "UPDATE bots SET memory_settings=$1::jsonb WHERE id=$2",
        json.dumps({"enabled": True, "max_notes_characters": 2}),
        seed.bot_id,
    )
    note = await database.fetchval("SELECT id FROM memories WHERE bot_id=$1", seed.bot_id)
    shorter = await service.change_note(access, seed.bot_id, note, "for")
    assert shorter is not None and shorter.text == "for"
    with pytest.raises(MemoryProblem):
        await service.change_note(access, seed.bot_id, note, "fore")


async def test_plan_crud_is_person_scoped_and_preserves_tainted_history(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    member = httpx.ASGITransport(app=_app(app_pool, seed.member_id, tickets))
    owner = httpx.ASGITransport(app=_app(app_pool, seed.owner_id, tickets))
    path = f"/api/spaces/{seed.space_id}/bots/{seed.bot_id}/plan"
    due = datetime(2027, 1, 2, 3, 4, tzinfo=UTC)
    async with (
        httpx.AsyncClient(transport=member, base_url="https://test") as member_client,
        httpx.AsyncClient(transport=owner, base_url="https://test") as owner_client,
    ):
        invalid = await member_client.post(path, json={"list": "later", "text": "No"})
        created = await member_client.post(
            path,
            json={"list": "goals", "text": "  Ship\nbackend ", "due": due.isoformat()},
        )
        assert created.status_code == 201, created.text
        entry_id = UUID(created.json()["id"])
        changed = await member_client.put(
            f"{path}/{entry_id}",
            json={"list": "upcoming", "text": "Ship safely", "clearDue": True},
        )
        member_list = await member_client.get(path)
        owner_list = await owner_client.get(path)
        removed = await member_client.delete(f"{path}/{entry_id}")

    assert invalid.status_code == 400
    assert created.status_code == 201
    assert created.json()["text"] == "Ship backend"
    assert changed.json()["list"] == "upcoming"
    assert changed.json()["due"] is None
    assert member_list.json()[0]["source"] == "person"
    assert owner_list.json() == []
    assert removed.status_code == 204

    tainted_id = uuid4()
    await database.execute(
        """
        INSERT INTO bot_plans (space_id,bot_id,audience_user_id,content)
        VALUES ($1,$2,$3,$4::jsonb)
        ON CONFLICT (space_id,bot_id,audience_user_id) DO UPDATE SET content=EXCLUDED.content
        """,
        seed.space_id,
        seed.bot_id,
        seed.member_id,
        json.dumps(
            {
                "goals": [
                    {
                        "id": str(tainted_id),
                        "text": "Untrusted idea",
                        "due": None,
                        "source": "tool:browser",
                        "source_ref": "message-7",
                        "tainted": True,
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                ],
                "upcoming": [],
                "loops": [],
                "ideas": [],
            }
        ),
    )
    service = MemoryPlans(app_pool)
    kept = await service.change_plan(
        Access(seed.space_id, seed.member_id),
        seed.bot_id,
        tainted_id,
        "ideas",
        "Reviewed idea",
        None,
        False,
    )
    assert kept is not None
    assert kept.source == "tool:browser"
    assert kept.sourceRef == "message-7"


async def test_forget_retry_claim_and_outage(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.memory.provider import MemoryLimits, MemoryProvider
    from drover.memory.retry import ForgetRetry

    seed = await _seed(database, app_pool)
    request = uuid4()
    await database.execute(
        """INSERT INTO memory_forget_requests(id,space_id,kind,person_id)
            VALUES($1,$2,'person',$3)""",
        request,
        seed.space_id,
        seed.owner_id,
    )
    calls: list[UUID] = []

    class Provider:
        limits = MemoryLimits()

        async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None:
            assert space == seed.space_id and person == seed.owner_id and thread is None
            calls.append(person)
            if len(calls) == 1:
                raise OSError

    retry = ForgetRetry(app_pool, cast("MemoryProvider", Provider()))
    assert await retry.sweep() == 0
    assert await retry.sweep() == 0
    assert calls == [seed.owner_id]
    await database.execute(
        "UPDATE memory_forget_requests SET attempted_at=now()-interval '31 minutes' WHERE id=$1",
        request,
    )
    assert sum(await asyncio.gather(retry.sweep(), retry.sweep())) == 1
    assert calls == [seed.owner_id] * 2
    assert (
        await database.fetchval("SELECT count(*) FROM memory_forget_requests WHERE id=$1", request)
        == 0
    )
