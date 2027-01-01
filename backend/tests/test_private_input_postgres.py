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
from test_event_parity_runs_postgres import _calls, _log, _then_done
from test_memory_feed import _feed
from test_run_shaping_postgres import _World, _world
from test_sandboxes_postgres import SyntheticProvider
from test_tool_rules_postgres import _failed_by, _fired, _rule

from drover.agents.history import _tool_call_id
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.policy import DEFAULT
from drover.private_input import broker, service
from drover.private_input.scope import Scope
from drover.sandboxes import SandboxBroker, SandboxRuntime, ensure_sandbox_tools
from drover.worker import cancellation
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


async def _request(world: _World, *, token: bool = True, answer: bool = True) -> tuple[UUID, str]:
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
    return run, path


async def _ask(world: _World, *, token: bool = True, answer: bool = True) -> tuple[UUID, str]:
    run, path = await _request(world, token=token, answer=answer)
    request = _tool_call_id(run, "private")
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
    "action",
    [
        "revoke",
        "cancel",
        "target",
        "grant",
        "lost",
        "unknown",
        "session",
        "membership",
        "logout",
        "stamp",
    ],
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
            elif action in {"logout", "stamp"}:
                waiting: asyncio.Future[int] = asyncio.get_running_loop().create_future()
                original_lock = service.locked

                async def observe(
                    work: TenantWork, *ids: UUID
                ) -> tuple[asyncpg.Record, asyncpg.Record]:
                    if not waiting.done() and asyncio.current_task() in inputs._deliveries:
                        waiting.set_result(work.connection.get_server_pid())
                    return await original_lock(work, *ids)

                monkeypatch.setattr(service, "locked", observe)
                async with asyncio.timeout(8), database.transaction():
                    await database.execute("SELECT id FROM runs WHERE id=$1 FOR UPDATE", run)
                    resume.set()
                    pid = await waiting
                    while not await database.fetchval(  # noqa: ASYNC110 - PostgreSQL exposes lock waits by polling.
                        "SELECT pg_backend_pid()=ANY(pg_blocking_pids($1))", pid
                    ):
                        await asyncio.sleep(0.01)
                    if action == "logout":
                        assert (await client.post("/api/sign-out")).status_code == 204
                    else:
                        await database.execute("UPDATE users SET security_stamp=$1", uuid4().hex)
            elif action == "membership":
                await database.execute("DELETE FROM memberships WHERE space_id=$1", world.space)
            elif action == "lost":
                await inputs.close()
        finally:
            resume.set()
            receipt = await sending
            await asyncio.gather(*inputs._deliveries)
        assert token not in receipt.text and not inputs.broker._entries
        expected_status = {"session": 401, "logout": 401, "stamp": 401, "membership": 404}.get(
            action, 409
        )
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
        headers = await _admin(world)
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


async def _admin(world: _World) -> dict[str, str]:
    database = world.database
    service = cast(Any, world.client)._transport.app.state.private_inputs
    other = await service.auth.accounts._create(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), first=False, terms=None
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')",
        uuid4(),
        world.space,
        other.user_id,
    )
    return {"authorization": "Bearer " + service.auth.tickets.issue("access", other)}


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


@pytest.mark.parametrize("effect", ["block", "stop"])
async def test_private_input_respects_rule_refusals(
    database: asyncpg.Connection, app_pool: DatabasePool, effect: str
) -> None:
    async with _chat(database, app_pool) as world:
        rule = await _rule(
            world,
            "No prompts",
            "before_tool",
            effect,
            [{"kind": "tool_is", "tools": ["conversation.request_input"]}],
        )
        world.reply[0] = _then_done(
            _calls(
                (
                    "private",
                    "conversation_request_input",
                    {"reason": "Choose a label", "fields": ["answer"]},
                )
            )
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Choose a label.")
        log = await _log(database, run)
        [event] = _fired(log)
        assert event["ruleId"] == str(rule) and event["effect"] == effect
        assert event["toolCallId"] == str(_tool_call_id(run, "private"))
        assert all(kind != "tool.approval_requested" for kind, _ in log)
        if effect == "stop":
            assert len(world.called) == 1
            stopped = f'Stopped by the rule "No prompts": {event["why"]}.'
            await _failed_by(database, run, stopped)
            assert log[-1][1]["error"] == {"kind": "stopped_by_rule", "message": stopped}
        else:
            assert (await world.status(run))["status"] == "completed"
            [reply] = [m for m in world.called[-1]["messages"] if m.get("role") == "tool"]
            assert json.loads(reply["content"]) == {
                "error": f'The rule "No prompts" does not allow this: {event["why"]}.'
            }


@pytest.mark.parametrize("admin_cancel", [True, False])
async def test_private_card_reports_the_terminal_decision(
    database: asyncpg.Connection, app_pool: DatabasePool, admin_cancel: bool
) -> None:
    async with _chat(database, app_pool) as world:
        client = world.client
        if admin_cancel:
            run, path = await _ask(world)
            response = await client.post(
                f"{world.prefix}/runs/{run}/cancel", headers=await _admin(world)
            )
            assert response.status_code == 200 and response.json()["status"] == "waiting"
            inputs = cast(Any, client)._transport.app.state.private_inputs
            await asyncio.wait_for(asyncio.gather(*inputs._watchers), timeout=6)
            assert await Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
            assert (await world.status(run))["status"] == "cancelled"
            assert len(world.called) == 1
            expected = "cancelled"
        else:
            run, path = await _request(world)
            call = _tool_call_id(run, "private")
            response = await client.post(
                f"{world.prefix}/tool-calls/{call}/decision", json={"approved": False}
            )
            assert response.status_code == 200
            expected = "declined"
        row = await database.fetchrow(
            "SELECT status,result,finished_at FROM tool_calls WHERE run_id=$1", run
        )
        assert row and row["status"] == "denied" and row["finished_at"]
        assert json.loads(row["result"]) == {"status": expected}
        card = (await client.get(path)).json()
        assert card["status"] == expected and card["expiresAt"] is None and card["fields"] == []


async def _screen_and_card(
    world: _World, provider: SyntheticProvider, *, typing: bool
) -> tuple[UUID, str, Runner, SandboxRuntime]:
    database, app_pool, client = world.database, world.pool, world.client
    bot = UUID(world.bot)
    user = await database.fetchval("SELECT created_by_user_id FROM bots WHERE id=$1", bot)
    sandbox = SandboxBroker(app_pool, world.vault, provider, DEFAULT)
    async with TenantScope(app_pool.raw_pool, TenantContext(world.space, user)).begin() as work:
        await ensure_sandbox_tools(work, world.space, sandbox.provider, DEFAULT)
        await work.commit()
    await database.execute(
        """UPDATE bots SET sandbox_policy='private',sandbox_settings='{"desktop":true,"network":"off"}'
           WHERE id=$1""",
        bot,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           SELECT space_id,$1,id,'ask','current' FROM tools WHERE name=$2""",
        bot,
        "computer.ask_secret" if typing else "computer.handover",
    )
    screen = sandbox.for_user(world.space, user)
    if typing:
        await screen.run(bot, "true")
    world.reply[0] = _then_done(
        _calls(
            ("screen", "computer_ask_secret", {"label": "Code", "x": 1, "y": 2})
            if typing
            else ("screen", "computer_handover", {"reason": "Take over"}),
            (
                "private",
                "conversation_request_input",
                {"reason": "Choose a label", "fields": ["answer"]},
            ),
        )
    )
    thread = (await client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()["id"]
    sent = await client.post(f"{world.prefix}/threads/{thread}/messages", json={"text": "Help me."})
    assert sent.status_code == 202
    run = UUID(sent.headers["location"].rsplit("/", 1)[1])
    runtime = Runtime(app_pool, world.vault)
    runtime.sandbox = sandbox
    runner = Runner(app_pool, runtime.execute, sandbox=sandbox)
    assert await runner.run_one()
    return run, thread, runner, screen


@pytest.mark.parametrize("screen_first", [True, False])
async def test_screen_takes_precedence_until_handback(
    database: asyncpg.Connection, app_pool: DatabasePool, screen_first: bool
) -> None:
    async with _chat(database, app_pool) as world:
        client = world.client
        run, thread, runner, _ = await _screen_and_card(world, SyntheticProvider(), typing=False)
        private = _tool_call_id(run, "private")
        screen = _tool_call_id(run, "screen")
        path = f"{world.prefix}/threads/{thread}/private-inputs/{private}"
        handback = f"{world.prefix}/tool-calls/{screen}/handback"
        reason = "SELECT status_reason FROM runs WHERE id=$1"
        assert await database.fetchval(reason, run) == "awaiting_takeover"
        opened = await client.post(
            f"{world.prefix}/tool-calls/{private}/decision", json={"approved": True}
        )
        assert opened.json()["statusReason"] == "awaiting_takeover"
        if screen_first:
            returned = await client.post(handback, json={"done": False})
            assert returned.json()["statusReason"] == "awaiting_input"
            assert not await runner.run_one()
        assert (await client.post(path + "/decline")).status_code == 200
        if not screen_first:
            assert await database.fetchval(reason, run) == "awaiting_takeover"
            assert (await client.post(handback, json={"done": False})).status_code == 200
        assert await database.fetchval(reason, run) == "awaiting_approval"
        inputs = cast(Any, client)._transport.app.state.private_inputs
        await asyncio.wait_for(asyncio.gather(*inputs._watchers), timeout=6)
        assert await runner.run_one()
        assert (await world.status(run))["status"] == "completed"


@pytest.mark.parametrize("interrupted", [False, True])
async def test_only_one_private_card_can_own_a_run_at_a_time(
    database: asyncpg.Connection, app_pool: DatabasePool, interrupted: bool
) -> None:
    async with _chat(database, app_pool) as world:
        client = world.client
        question: dict[str, object] = {"reason": "Choose a label", "fields": ["answer"]}
        world.reply[0] = _then_done(
            _calls(
                ("first", "conversation_request_input", question),
                ("second", "conversation_request_input", question | {"reason": "Choose a color"}),
            )
        )
        thread = (await client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()["id"]
        run = await world.run(thread, "Help me.")
        first, second = (_tool_call_id(run, name) for name in ("first", "second"))
        decision = f"{world.prefix}/tool-calls/{second}/decision"
        opened = await client.post(
            f"{world.prefix}/tool-calls/{first}/decision", json={"approved": True}
        )
        assert opened.status_code == 200
        assert (await client.post(decision, json={"approved": True})).status_code == 409
        path = f"{world.prefix}/threads/{thread}/private-inputs/{first}"
        card = (await client.get(path)).json()
        inputs = cast(Any, client)._transport.app.state.private_inputs
        if interrupted:
            (watcher,) = inputs._watchers
            watcher.cancel()
            with pytest.raises(asyncio.CancelledError):
                await watcher
        else:
            assert (await client.post(path + "/decline")).status_code == 200
            await asyncio.wait_for(asyncio.gather(*inputs._watchers), timeout=6)
        assert (await client.post(decision, json={"approved": True})).status_code == 200
        if interrupted:
            owner = "SELECT result->>'owner' FROM tool_calls WHERE id=$1"
            pid = await database.fetchval(owner, first)
            assert pid and pid == await database.fetchval(owner, second)
            stale = await client.post(
                path + "/submit",
                json={
                    "confirmation": card["confirmation"],
                    "ttlMinutes": 1,
                    "answer": "Green",
                    "shareAnswer": True,
                },
            )
            assert stale.status_code == 409
            assert (await client.get(path.rsplit("/", 1)[0] + f"/{second}")).status_code == 200


@pytest.mark.parametrize("typing_first", [True, False])
async def test_worker_cannot_recover_a_live_screen_or_private_card(
    database: asyncpg.Connection, app_pool: DatabasePool, typing_first: bool
) -> None:
    async with _chat(database, app_pool) as world:
        provider = SyntheticProvider()
        provider.block_secret = True
        run, thread, runner, screen = await _screen_and_card(world, provider, typing=True)
        client = world.client
        private = _tool_call_id(run, "private")
        secret = _tool_call_id(run, "screen")
        decision = f"{world.prefix}/tool-calls/{private}/decision"
        reason = "SELECT status_reason FROM runs WHERE id=$1"
        assert await database.fetchval(reason, run) == "awaiting_takeover"
        path = f"{world.prefix}/threads/{thread}/private-inputs/{private}"
        inputs = cast(Any, client)._transport.app.state.private_inputs

        async def open_card() -> None:
            opened = await client.post(decision, json={"approved": True})
            assert opened.status_code == 200
            assert opened.json()["statusReason"] == "awaiting_takeover"

        async def answer_card() -> None:
            card = (await client.get(path)).json()
            receipt = await client.post(
                path + "/submit",
                json={
                    "confirmation": card["confirmation"],
                    "ttlMinutes": 1,
                    "answer": "Green",
                    "shareAnswer": True,
                },
            )
            assert receipt.status_code == 200
            await asyncio.gather(*inputs._deliveries)
            assert (await client.get(path)).json()["status"] == "used"
            await asyncio.wait_for(asyncio.gather(*inputs._watchers), timeout=6)

        if not typing_first:
            await open_card()
        typing = asyncio.create_task(
            screen.submit_secret(UUID(world.bot), secret, "one-time-value", 1, 2)
        )
        try:
            await asyncio.wait_for(provider.secret_started.wait(), timeout=8)
            if typing_first:
                await open_card()
            assert not await runner.run_one()
            if typing_first:
                await answer_card()
                assert await database.fetchval(reason, run) == "awaiting_takeover"
                assert not await runner.run_one()
        finally:
            provider.secret_release.set()
            await asyncio.wait_for(typing, timeout=8)
        assert provider.secret_submissions == [(1, 2, False)]
        if not typing_first:
            assert await database.fetchval(reason, run) == "awaiting_input"
            assert not await runner.run_one()
            await answer_card()
        assert await database.fetchval(reason, run) == "awaiting_approval"
        assert await runner.run_one()
        assert (await world.status(run))["status"] == "completed"


async def test_interrupted_screen_finish_releases_the_screen_before_card_approval(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _chat(database, app_pool) as world:
        run, thread, runner, screen = await _screen_and_card(
            world, SyntheticProvider(), typing=True
        )

        async def interrupted(bot: UUID, call: UUID, result: dict[str, object]) -> None:
            raise TimeoutError

        monkeypatch.setattr(screen, "_finish_secret", interrupted)
        with pytest.raises(TimeoutError):
            await screen.submit_secret(
                UUID(world.bot), _tool_call_id(run, "screen"), "one-time-value", 1, 2
            )
        assert (
            await database.fetchval("SELECT status_reason FROM runs WHERE id=$1", run)
            == "awaiting_approval"
        )
        private = _tool_call_id(run, "private")
        opened = await world.client.post(
            f"{world.prefix}/tool-calls/{private}/decision", json={"approved": True}
        )
        assert opened.json()["statusReason"] == "awaiting_input"
        assert not await runner.run_one()
        path = f"{world.prefix}/threads/{thread}/private-inputs/{private}"
        assert (await world.client.post(path + "/decline")).status_code == 200
        assert await runner.run_one()
        assert (await world.status(run))["status"] == "completed"


async def test_cancellation_locks_the_call_before_interrupted_typing_can_expire_it(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _chat(database, app_pool) as world:
        provider = SyntheticProvider()
        provider.block_secret = True
        run, _, runner, screen = await _screen_and_card(world, provider, typing=True)
        secret = _tool_call_id(run, "screen")
        expire = cancellation.expire

        async def cancel_while_typing(work: TenantWork, runs: list[UUID]) -> None:
            # Cancellation owns the run. Wait until the typing cleanup needs that same row.
            provider.secret_release.set()
            async with asyncio.timeout(8):
                while not await database.fetchval(  # noqa: ASYNC110 - Observe the real PostgreSQL lock wait.
                    "SELECT true FROM pg_stat_activity WHERE $1=ANY(pg_blocking_pids(pid))",
                    work.connection.get_server_pid(),
                ):
                    await asyncio.sleep(0.01)
            await work.connection.execute(
                "SELECT id FROM tool_calls WHERE id=$1 FOR UPDATE NOWAIT", secret
            )
            await expire(work, runs)

        async def interrupted(bot: UUID, call: UUID, result: dict[str, object]) -> None:
            raise TimeoutError

        monkeypatch.setattr(cancellation, "expire", cancel_while_typing)
        monkeypatch.setattr(screen, "_finish_secret", interrupted)
        typing = asyncio.create_task(
            screen.submit_secret(UUID(world.bot), secret, "one-time-value", 1, 2)
        )
        try:
            await asyncio.wait_for(provider.secret_started.wait(), timeout=8)
            cancelled = await world.client.post(f"{world.prefix}/runs/{run}/cancel")
            assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        finally:
            provider.secret_release.set()
            with pytest.raises(TimeoutError):
                await typing
        row = await database.fetchrow("SELECT status,result FROM tool_calls WHERE id=$1", secret)
        assert row and row["status"] == "denied" and json.loads(row["result"])["typed"] is False
        assert provider.secret_submissions == [(1, 2, False)]
        assert not await runner.run_one()


async def test_consumption_holds_session_and_stamp_until_commit(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _chat(database, app_pool) as world:
        run, path = await _ask(world, token=False)
        client = world.client
        card = (await client.get(path)).json()
        consuming, resume = asyncio.Event(), asyncio.Event()
        original = service.transition

        async def pause(
            work: TenantWork,
            row: asyncpg.Record,
            call: UUID,
            status: str,
            expiry: datetime | None = None,
            **kwargs: Any,
        ) -> None:
            await original(work, row, call, status, expiry, **kwargs)
            if status == "consuming":
                consuming.set()
                await resume.wait()

        monkeypatch.setattr(service, "transition", pause)
        receipt = await client.post(
            path + "/submit",
            json={
                "confirmation": card["confirmation"],
                "ttlMinutes": 1,
                "answer": "Green",
                "shareAnswer": True,
            },
        )
        assert receipt.status_code == 200
        try:
            await asyncio.wait_for(consuming.wait(), timeout=10)
            user = await database.fetchval("SELECT principal_user_id FROM runs WHERE id=$1", run)
            for sql in (
                "SELECT id FROM users WHERE id=$1 FOR NO KEY UPDATE NOWAIT",
                "SELECT id FROM user_sessions WHERE user_id=$1 FOR NO KEY UPDATE NOWAIT",
            ):
                with pytest.raises(asyncpg.LockNotAvailableError):
                    await database.execute(sql, user)
        finally:
            resume.set()
            inputs = cast(Any, client)._transport.app.state.private_inputs
            await asyncio.gather(*inputs._deliveries)
        assert (await client.get(path)).json()["status"] == "used"
        assert (await client.post("/api/sign-out")).status_code == 204
