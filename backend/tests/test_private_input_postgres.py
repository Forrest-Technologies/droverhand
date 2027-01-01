"""Drive the actual tool gate, checkpoint, card and resumed provider with synthetic data."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from test_event_parity_runs_postgres import _calls, _then_done
from test_memory_feed import _feed
from test_run_shaping_postgres import _World, _world

from drover.agents.history import _tool_call_id
from drover.app import create_app
from drover.data import DatabasePool
from drover.private_input import broker
from drover.private_input.scope import Scope
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime


@asynccontextmanager
async def _chat(database: asyncpg.Connection, pool: DatabasePool) -> AsyncIterator[_World]:
    async with _world(database, pool) as world:
        try:
            yield world
        finally:
            await cast(Any, world.client)._transport.app.state.private_inputs.close()


async def _ask(world: _World, *, token: bool = True, answer: bool = True) -> tuple[UUID, str]:
    question: dict[str, object] = {"reason": "Check the build", "fields": ["answer"]}
    if token:
        question.update(
            fields=["answer", "githubToken"] if answer else ["githubToken"],
            repository="sample/repository",
        )
    world.reply[0] = _then_done(_calls(("private", "conversation_request_input", question)))
    thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()["id"]
    run = await world.run(thread, "Check the latest build.")
    assert (await world.status(run))["status"] == "waiting"
    request = _tool_call_id(run, "private")
    path = f"{world.prefix}/threads/{thread}/private-inputs/{request}"
    assert (await world.client.get(path)).status_code == 404
    approved = await world.client.post(
        f"{world.prefix}/tool-calls/{request}/decision", json={"approved": True}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["statusReason"] == "awaiting_input"
    return run, path


async def test_private_card_resumes_once_without_disclosing_the_token(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fixture = json.loads(
        (Path(__file__).parents[2] / "contracts/openapi/private-input.json").read_bytes()
    )
    secret = secrets.token_urlsafe(32)
    sent = []

    def read(scope: Scope, credential: bytearray, expiry: datetime, deadline: float) -> str:
        sent.append(
            credential == secret.encode() and scope.prompt.repository == "sample/repository"
        )
        return "passed"

    monkeypatch.setattr(broker, "_github", read)
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world)
        client = world.client
        pending = await client.get(path)
        assert pending.status_code == 200, pending.text
        assert "no-store" in pending.headers["cache-control"]
        card = pending.json()
        assert card["status"] == "pending"
        assert [f["sharedWithAgent"] for f in card["fields"]] == [True, False]
        assert (
            card["destination"]
            == "https://api.github.com/repos/sample/repository/actions/runs?per_page=1"
        )
        assert (await client.get("http://localhost" + path)).status_code == 400
        assert (await client.post(path + "/submit", content=b"x" * 8193)).status_code == 413
        assert (
            await client.get(path, headers={"Authorization": "Bearer invalid"})
        ).status_code == 401
        assert (await client.get(path.replace(path.split("/")[5], str(uuid4())))).status_code == 404
        card_keys = {"requestId", "runId", "botId", "confirmation", "expiresAt"}
        assert fixture["card"] | {k: card[k] for k in card_keys} == card
        body = fixture["submissionBeforeAddingToken"] | {
            "confirmation": card["confirmation"],
            "githubToken": secret,
        }
        overrides: list[dict[str, object]] = [
            {"ttlMinutes": 2},
            {"ttlMinutes": True},
            {"shareAnswer": False},
            {"answer": secret},
            {"confirmation": "changed"},
            {"destination": secret},
        ]
        for override in overrides:
            bad = await client.post(path + "/submit", json=body | override)
            assert bad.status_code == 400
            assert secret not in bad.text
        vault_before = await database.fetch("SELECT id,xmin::text FROM secrets ORDER BY id")
        runner = Runner(app_pool, Runtime(app_pool, world.vault).execute)
        assert not await runner.run_one()
        first, second = await asyncio.gather(
            *(client.post(path + "/submit", json=body) for _ in range(2))
        )
        assert sorted([first.status_code, second.status_code]) == [200, 409]
        inputs = cast(Any, client)._transport.app.state.private_inputs
        await asyncio.gather(*inputs._deliveries)
        assert sent == [True]
        assert secret not in first.text + second.text
        assert (await client.post(path + "/revoke")).status_code == 409
        assert sum(await asyncio.gather(runner.run_one(), runner.run_one())) == 1
        assert (await world.status(run))["status"] == "completed"
        assert len(world.called) == 2
        results = [m for m in world.called[-1]["messages"] if m.get("role") == "tool"]
        assert json.loads(results[-1]["content"]) == fixture["agentResult"]
        for fmt in ("markdown", "json"):
            exported = await client.get(path.split("/private-inputs")[0] + "/export?format=" + fmt)
            assert exported.status_code == 200 and secret not in exported.text
        reply = await database.fetchval(
            "SELECT id FROM messages WHERE run_id=$1 AND role='assistant' ORDER BY position DESC LIMIT 1",
            run,
        )
        fork = await client.post(path.split("/private-inputs")[0] + f"/messages/{reply}/fork")
        assert fork.status_code == 201
        forked = fork.headers["location"] + "/private-inputs"
        assert (await client.get(forked)).json() == []
        assert (
            await client.post(forked + "/" + card["requestId"] + "/submit", json=body)
        ).status_code == 404
        assert await database.fetch("SELECT id,xmin::text FROM secrets ORDER BY id") == vault_before
        user = await database.fetchval("SELECT principal_user_id FROM runs WHERE id=$1", run)
        claim = Claim(
            run, world.space, user, "", 0, UUID(path.split("/")[5]), UUID(world.bot), user
        )
        async with _feed(database, app_pool, claim.bot) as (memory, provider):
            await memory.remember(claim)
            assert provider.requests and secret not in json.dumps(provider.requests)
        assert secret not in caplog.text
        assert secret not in json.dumps(world.called)
        assert secret not in (await client.get(path)).text
        for sql in (
            "SELECT row_to_json(t)::text FROM runs t",
            "SELECT row_to_json(t)::text FROM tool_calls t",
            "SELECT row_to_json(t)::text FROM messages t",
            "SELECT row_to_json(t)::text FROM run_events t",
            "SELECT row_to_json(t)::text FROM audit_log t",
            "SELECT row_to_json(t)::text FROM agent_sessions t",
        ):
            assert all(secret not in row[0] for row in await database.fetch(sql))


@pytest.mark.parametrize("action", ["decline", "answer", "restart", "expiry"])
async def test_private_input_endings(
    database: asyncpg.Connection, app_pool: DatabasePool, action: str
) -> None:
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world, token=False)
        client = world.client
        inputs = cast(Any, client)._transport.app.state.private_inputs
        collection, key = path.rsplit("/", 1)
        assert (await client.get(collection)).json() == [key]
        pending = (await client.get(path)).json()
        body = {
            "confirmation": pending["confirmation"],
            "ttlMinutes": 1,
            "answer": "Green",
            "shareAnswer": True,
        }
        assert (
            await client.post(
                path + "/submit", json={**body, "githubToken": secrets.token_urlsafe()}
            )
        ).status_code == 400
        if action == "decline":
            response = await client.post(path + "/decline")
            assert response.json() == {"status": "declined", "expiresAt": None}
            expected = {"status": "declined"}
        elif action == "answer":
            receipt = await client.post(path + "/submit", json=body)
            assert receipt.json()["status"] == "submitted" and set(receipt.json()) == {
                "status",
                "expiresAt",
            }
            await asyncio.gather(*inputs._deliveries)
            expected = {"status": "used", "answer": "Green"}
        elif action == "restart":
            await inputs.close()
            expected = {"status": "unavailable"}
        else:
            await database.execute(
                """UPDATE tool_calls SET result=jsonb_set(result,'{expiresAt}',to_jsonb(clock_timestamp())) WHERE id=$1""",
                UUID(key),
            )
            assert (await client.get(path)).json()["status"] == "expired"
            await asyncio.wait_for(asyncio.gather(*inputs._watchers), timeout=6)
            expected = {"status": "expired"}
        assert (await client.post(path + "/submit", json=body)).status_code == 409
        runner = Runner(app_pool, Runtime(app_pool, world.vault).execute)
        assert await runner.run_one()
        assert (await world.status(run))["status"] == "completed"
        assert (await client.get(collection)).json() == []
        results = [m for m in world.called[-1]["messages"] if m.get("role") == "tool"]
        assert json.loads(results[-1]["content"]) == expected


@pytest.mark.parametrize(
    "action", ["revoke", "cancel", "target", "grant", "lost", "unknown", "session", "membership"]
)
async def test_submission_cannot_be_replayed_or_redirected(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world)
        client = world.client
        inputs = cast(Any, client)._transport.app.state.private_inputs
        pending = (await client.get(path)).json()
        token = secrets.token_urlsafe(32)
        sent = []

        def read(scope: Scope, credential: bytearray, expiry: datetime, deadline: float) -> str:
            sent.append(True)
            raise TimeoutError(token)

        monkeypatch.setattr(broker, "_github", read)
        body = {
            "confirmation": pending["confirmation"],
            "ttlMinutes": 15,
            "answer": "Green",
            "shareAnswer": True,
            "githubToken": token,
        }
        entered, resume = asyncio.Event(), asyncio.Event()
        original = inputs.deliver

        async def hold(*args: object) -> None:
            entered.set()
            await resume.wait()
            await original(*args)

        monkeypatch.setattr(inputs, "deliver", hold)
        sending = asyncio.create_task(client.post(path + "/submit", json=body))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            submitted = (await client.get(path)).json()
            assert submitted["status"] == "submitted" and submitted["fields"] == []
            assert "Green" not in json.dumps(submitted) and token not in json.dumps(submitted)
            if action == "revoke":
                revoked = await client.post(path + "/revoke")
                assert revoked.json() == {"status": "revoked", "expiresAt": None}
            elif action == "cancel":
                assert (await client.post(f"{world.prefix}/runs/{run}/cancel")).status_code == 200
            elif action == "target":
                await database.execute(
                    """UPDATE tool_calls SET arguments=arguments||'{"repository":"different/repo"}'::jsonb WHERE run_id=$1""",
                    run,
                )
                assert (await client.get(path)).status_code == 409
            elif action == "grant":
                await database.execute(
                    "DELETE FROM tool_grants WHERE tool_id=(SELECT tool_id FROM tool_calls WHERE run_id=$1)",
                    run,
                )
                assert (await client.get(path)).status_code == 409
            elif action == "session":
                await database.execute("DELETE FROM user_sessions")
            elif action == "membership":
                await database.execute("DELETE FROM memberships WHERE space_id=$1", world.space)
            elif action == "lost":
                await inputs.close()
        finally:
            resume.set()
            receipt = await sending
            await asyncio.gather(*inputs._deliveries)
        assert token not in receipt.text and not inputs.broker._entries
        expected_status = {"session": 401, "membership": 404}.get(action, 409)
        assert (await client.post(path + "/submit", json=body)).status_code == expected_status
        assert sent == ([True] if action == "unknown" else [])
        if action in {"revoke", "unknown", "lost"}:
            assert await Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
            assert (await world.status(run))["status"] == "completed"
            assert token not in json.dumps(world.called)
            assert sent == ([True] if action == "unknown" else [])


async def test_other_members_cannot_use_the_card(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world)
        client = world.client
        service = cast(Any, client)._transport.app.state.private_inputs
        other = await service.auth.accounts._create(
            f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), first=False, terms=None
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')",
            uuid4(),
            world.space,
            other.user_id,
        )
        headers = {"authorization": "Bearer " + service.auth.tickets.issue("access", other)}
        assert (await client.get(path, headers=headers)).status_code == 404
        assert (await client.get(path.rsplit("/", 1)[0], headers=headers)).json() == []
        assert (await client.post(path + "/decline", headers=headers)).status_code == 404
        assert (await client.post(path + "/revoke", headers=headers)).status_code == 404
        assert (
            await client.post(
                path + "/submit", json={"confirmation": "other", "ttlMinutes": 1}, headers=headers
            )
        ).status_code == 404
        assert (await world.status(run))["status"] == "waiting"


async def test_only_winning_replica_dispatches_a_secret_only_request(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world, answer=False)
        first = world.client
        owner = cast(Any, first)._transport.app.state.private_inputs
        second_app = create_app(app_pool, owner.auth.tickets, vault=world.vault)
        peer = second_app.state.private_inputs
        card = (await first.get(path)).json()
        assert [f["name"] for f in card["fields"]] == ["githubToken"]
        token = secrets.token_urlsafe(32)
        body = {"confirmation": card["confirmation"], "ttlMinutes": 1, "githubToken": token}
        seen = []

        def build(scope: Scope, credential: bytearray, expiry: datetime, deadline: float) -> str:
            seen.append(credential == token.encode())
            return "failed"

        monkeypatch.setattr(broker, "_github", build)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=second_app),
            base_url=first.base_url,
            headers=first.headers,
        ) as second:
            try:
                assert (await second.get(path)).json() == card
                refused = await second.post(
                    path + "/submit", json=body | {"answer": "unexpected", "shareAnswer": True}
                )
                assert refused.status_code == 400
                results = await asyncio.gather(
                    *(client.post(path + "/submit", json=body) for client in (second, first))
                )
                assert sorted(r.status_code for r in results) == [200, 409]
                await asyncio.gather(*owner._deliveries, *peer._deliveries)
                assert seen == [True] and not owner.broker._entries and not peer.broker._entries
                assert await Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
                assert (await world.status(run))["status"] == "completed"
                tools = [m for m in world.called[-1]["messages"] if m.get("role") == "tool"]
                assert json.loads(tools[-1]["content"]) == {"status": "used", "build": "failed"}
                assert token not in json.dumps(world.called)
            finally:
                await peer.close()
