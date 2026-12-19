"""Exercise actual HTTP provider transport with a loopback-only synthetic server."""

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import asyncpg
import httpx
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents.events import AgentEvent, RunFinished
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import Policy
from drover.vault import Vault
from drover.voice.call_work import CARD_RUN_GUIDANCE
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime


async def test_provider_turn(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    provider = web.Application()
    secret = secrets.token_urlsafe(32)
    called = []

    async def models(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer " + secret
        return web.json_response(
            {"data": [{"id": "local-test"}, {"id": "local-test"}, {"id": "spare"}]}
        )

    async def reply(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer " + secret
        called.append(await request.json())
        chunks = [
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "Hello "},
                        "finish_reason": None,
                    }
                ]
            },
            {"choices": [{"index": 0, "delta": {"content": "world"}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
            },
        ]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return web.Response(text=body, content_type="text/event-stream")

    provider.router.add_get("/v1/models", models)
    provider.router.add_post("/v1/chat/completions", reply)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    prefix = f"/api/spaces/{space}"
    async with (
        TestServer(provider, host="127.0.0.1") as remote,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, vault=vault)),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", user)},
        ) as client,
    ):
        create = await client.post(
            prefix + "/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Loopback",
                "baseUrl": str(remote.make_url("/v1")),
                "apiKey": secret,
            },
        )
        cid = UUID(create.json()["id"])
        path = f"{prefix}/model-connections/{cid}"
        assert (await client.post(path + "/test")).json()["succeeded"]
        assert len((await client.post(path + "/models/refresh")).json()["models"]) == 2
        limited = Policy.load({"Drover__Policy__Rules__MaxModelsPerConnection": "1"})
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=create_app(app_pool, tickets, vault=vault, policy=limited)
            ),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", user)},
        ) as restricted:
            refusal = (await restricted.post(path + "/models/refresh")).json()
            assert refusal["failure"] == "rejected" and not refusal["succeeded"]
            assert len(refusal["models"]) == 2
        created = await client.post(
            prefix + "/bots",
            json={
                "name": "Example",
                "instructions": "Be clear.",
                "modelConnectionId": str(cid),
                "model": "local-test",
            },
        )
        assert created.status_code == 201, created.text
        bot = created.json()["id"]
        status = await client.get(prefix + "/status")
        assert status.status_code == 200
        assert status.json()["serverRowsShown"]
        assert {row["area"] for row in status.json()["rows"]} == {"server", "space"}
        assert secret not in status.text
        thread = (await client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
        options = await client.get(prefix + f"/bots/{bot}/limits/options")
        assert options.status_code == 200 and options.json()["maxSteps"] is None
        star = {"connectionId": str(cid), "model": "local-test", "favorite": True}
        assert (await client.put(prefix + "/model-favorites", json=star)).status_code == 204
        assert (await client.get(prefix + "/models")).json()["models"][0]["favorite"]
        picker = f"{prefix}/threads/{thread}/model"
        assert (await client.get(picker + "s?allConnections=true")).json()[
            "botModelConnectionId"
        ] == str(cid)
        assert (
            await client.put(picker, json={"connectionId": str(uuid4()), "model": "denied"})
        ).status_code == 400
        assert (await client.put(picker, json={"model": "local-test"})).json()["chosen"] is None
        assert (await client.put(picker, json={"webSearch": "on"})).status_code == 400
        defaults = prefix + "/model-fallbacks"
        spare = {"connectionId": str(cid), "model": " spare "}
        for invalid in [
            [spare] * 2,
            [dict(spare, model="absent")],
            [dict(spare, connectionId=str(uuid4()))],
            [spare] * 6,
        ]:
            assert (await client.put(defaults, json={"fallbacks": invalid})).status_code == 400
        assert (await client.get(defaults)).json() == {"fallbacks": []}
        saved = await client.put(defaults, json={"fallbacks": [spare]})
        assert saved.json() == {"fallbacks": [dict(spare, model="spare")]}
        assert (await client.get(defaults)).json() == saved.json()
        chain = await client.get(prefix + f"/bots/{bot}/model-chain")
        assert [entry["model"] for entry in chain.json()["models"]] == ["local-test", "spare"]
        projects = prefix + "/projects"
        assert (
            await client.post(projects, json={"name": "bad", "botIds": [str(uuid4())]})
        ).status_code == 400
        project = await client.post(
            projects, json={"name": "Project", "botIds": [bot, bot], "instructions": "In scope."}
        )
        assert project.status_code == 201
        target = project.headers["location"]
        assert (await client.put(target, json={"description": " Changed "})).json()["botIds"] == [
            bot
        ]
        assert (await client.get(target)).json()["description"] == "Changed"
        assigned = await client.put(
            f"{prefix}/threads/{thread}/project", json={"projectId": project.json()["id"]}
        )
        assert assigned.status_code == 200
        assert (await client.get(target + "/threads")).json()[0]["id"] == thread
        messages = f"{prefix}/threads/{thread}/messages"
        sent = await client.post(messages, json={"text": "Hi"})
        assert sent.status_code == 202
        assert await Runner(app_pool, Runtime(app_pool, vault).execute).run_one()
        assert len(called) == 1
        # A new bot may show cards, so its run is told how, after the instructions (RunExecutor).
        assert [m["content"] for m in called[0]["messages"]] == [
            "Be clear.",
            "In scope.",
            CARD_RUN_GUIDANCE,
            "Hi",
        ]
        state = (await client.get(sent.headers["location"])).json()
        assert state["status"] == "completed"
        assert await database.fetchval("SELECT usage->>'model_calls' FROM runs") == "1"
        assert (await client.get(messages)).json()[-1]["parts"][0]["text"] == "Hello world"
        assert (await client.delete(target)).status_code == 204
        assert (await client.get(f"{prefix}/threads/{thread}")).json()["projectId"] is None
        assert (await client.get(prefix + "/usage")).status_code == 400
        period = {"period": "7d", "zone": "Europe/Berlin"}
        report = await client.get(prefix + "/usage", params=period)
        assert report.json()["crew"][0]["own"]["inputTokens"] == 9
        details = await client.get(sent.headers["location"] + "/usage")
        assert details.json()["own"]["leavesOutUnpriced"] and details.json()["tree"] is None
        expensive = await client.get(prefix + f"/usage/bots/{bot}/runs", params=period)
        assert expensive.json()["runs"][0]["usage"] == details.json()["own"]
        assert await database.fetchval("SELECT input_tokens FROM usage_records") == 9
        await database.execute("""UPDATE model_catalog SET pricing='{"input_per_million":2,"output_per_million":5,"currency":"USD"}'
            WHERE model='spare'""")
        assert (await client.put(picker, json={"model": "spare"})).status_code == 200
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            VALUES ($1,$2,$3,'Mask split reply',true,0,'before_reply','redact',
                '[{"kind":"text_contains","entries":["Hello world"]}]'),
                ($4,$2,$3,'No launch codes',true,1,'message_arrives','block',
                '[{"kind":"text_contains","entries":["launch codes"]}]')""",
            uuid4(),
            space,
            UUID(bot),
            uuid4(),
        )
        priced = await client.post(messages, json={"text": "Priced"})
        assert await Runner(app_pool, Runtime(app_pool, vault).execute).run_one()
        totals = (await client.get(priced.headers["location"])).json()["usage"]
        assert totals["cost"] == 0.000028
        assert (
            await database.fetchval("SELECT model FROM usage_records WHERE cost IS NOT NULL")
            == "spare"
        )
        assert (await client.get(messages)).json()[-1]["model"] == "spare"
        assert (await client.get(messages)).json()[-1]["parts"][0]["text"] == "[redacted]"
        # An arrival rule never rewrites a person's message: it lets it through or withholds it
        # (RunRules.CheckArrivals; a redaction there is refused when the rule is saved).
        assert "Priced" in json.dumps(called[-1])
        # Cancel after the framework has yielded its terminal event but before publication.
        previous = await database.fetchval("SELECT xmin::text FROM agent_sessions")
        assert previous
        cancelled = (await client.post(messages, json={"text": "Cancel me"})).headers["location"]

        async def interrupt(claim: Claim) -> AsyncIterator[AgentEvent]:
            async for event in Runtime(app_pool, vault).execute(claim):
                if isinstance(event, RunFinished):
                    assert (await client.post(cancelled + "/cancel")).status_code == 200
                yield event

        assert await Runner(app_pool, interrupt).run_one()
        assert (await client.get(cancelled)).json()["status"] == "cancelled"
        assert await database.fetchval("SELECT xmin::text FROM agent_sessions") == previous
        await database.execute(
            """UPDATE spaces SET settings=settings||'{"allow_private_addresses":false}'::jsonb"""
        )
        assert not (await client.post(path + "/test")).json()["succeeded"]
        failed = await client.post(messages, json={"text": "Again"})
        location = failed.headers["location"]
        assert await Runner(app_pool, Runtime(app_pool, vault).execute).run_one()
        assert (await client.get(location)).json()["status"] == "failed"
        # Retention can discard queue events while the failed run remains retryable.
        await database.execute(
            "DELETE FROM run_events WHERE root_run_id=$1", UUID(location.rsplit("/", 1)[1])
        )
        attempts = await asyncio.gather(*(client.post(location + "/retry") for _ in range(2)))
        assert sorted(attempt.status_code for attempt in attempts) == [202, 409]
        assert await database.fetchval("SELECT count(*) FROM runs WHERE status='queued'") == 1
        assert len(called) == 3
