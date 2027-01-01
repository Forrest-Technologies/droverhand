"""Exercise paired screen reads through the worker, broker and loopback model transport."""

from __future__ import annotations

import asyncio
import json
from io import BytesIO
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from PIL import Image
from test_cleared_at_postgres import _thread
from test_event_parity_runs_postgres import _calls
from test_run_shaping_postgres import _chunks, _world

from drover.connectors.broker import ConnectorBroker
from drover.connectors.contracts import (
    ConnectorJobResultRequest,
    ConnectorScreen,
    ConnectorStateRequest,
    PairConnectorRequest,
)
from drover.connectors.previews import ScreenPreviews
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

_TREE = "Fixture tree"
_DESCRIPTION = "Teal fixture square"
_QUESTION = "What color is the square?"
_CHAT = "Read the paired fixture screen"


@pytest.mark.parametrize(
    "case",
    [
        "reader",
        "recovered",
        "legacy",
        "override",
        "cleared",
        "direct",
        "tree",
        "nonvision_reader",
        "reader_error",
        "redact_tree",
        "redact_description",
        "revoke_consent",
        "clear_during_reader",
        "step_limit",
    ],
)
async def test_paired_look_routes_the_frame(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    async with _world(database, app_pool) as world:
        bot = UUID(world.bot)
        owner = await database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1", world.space
        )
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1", bot
        )
        tested = await world.client.post(f"{world.prefix}/model-connections/{connection}/test")
        assert tested.json()["succeeded"], tested.text
        await database.execute(
            """UPDATE model_catalog SET operator_capabilities=jsonb_build_object('vision',$2::bool)
               WHERE model_connection_id=$1 AND model='local-test'""",
            connection,
            case in {"override", "direct", "nonvision_reader", "reader_error"},
        )
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
                 capabilities,operator_capabilities,state,last_seen_at)
               VALUES($1,$2,'eye','Eye','{"vision":true}',
                      jsonb_build_object('vision',$3::bool),'available',now())""",
            world.space,
            connection,
            case != "nonvision_reader",
        )
        definition = f"{world.prefix}/bots/{world.bot}/definition"
        reader: dict[str, str] | None = {"modelConnectionId": str(connection), "model": "eye"}
        if case == "legacy":
            await database.execute(
                """UPDATE bots SET sandbox_settings=jsonb_build_object('screenReader',$2::jsonb)
                   WHERE id=$1""",
                bot,
                json.dumps(reader),
            )
        else:
            saved = await world.client.put(
                definition, json={"sandboxSettings": {"screenReader": reader}}
            )
            assert saved.is_success, saved.text
        if case in {"cleared", "direct"}:
            reader = None
            cleared = await world.client.put(
                definition, json={"sandboxSettings": {"screenReader": reader}}
            )
            assert cleared.is_success, cleared.text
        settings = (await world.client.get(definition)).json()
        assert settings["sandboxPolicy"] == "none"
        assert not settings["sandboxSettings"]["desktop"]
        assert settings["sandboxSettings"]["screenReader"] == reader
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                   granted_by_user_id,is_direct)
               SELECT space_id,$1,id,'allow','current',$2,true FROM tools
               WHERE name='local.look' AND space_id=$3""",
            bot,
            owner,
            world.space,
        )
        if case in {"redact_tree", "redact_description"}:
            await database.execute(
                """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
                     conditions)
                   VALUES($1,$2,$3,'Private screen text',true,0,'after_tool','redact',$4::jsonb)""",
                uuid4(),
                world.space,
                bot,
                json.dumps(
                    [
                        {
                            "kind": "text_contains",
                            "entries": [_TREE if case == "redact_tree" else _DESCRIPTION],
                        }
                    ]
                ),
            )
        service = Connectors(app_pool, DEFAULT)
        pairing = await service.create_pairing(world.space, owner)
        paired = await service.pair(
            PairConnectorRequest(code=pairing.code, name="Fixture", platform="macos", version="1.0")
        )
        await service.update_state(
            paired.identity,
            ConnectorStateRequest(
                folders=[],
                agents=[],
                version="1.0",
                allowRoutines=False,
                allowShared=False,
                screen=ConnectorScreen(width=16, height=16, platform="macos"),
            ),
        )
        thread = await _thread(world)
        await database.execute(
            """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
                   audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,'screen')""",
            world.space,
            paired.identity.connector_id,
            UUID(thread),
            bot,
            owner,
        )
        args: dict[str, object] = {"computer": "Fixture", "window": "7"}
        args.update(
            {"treeOnly": True, "find": "fixture"} if case == "tree" else {"question": _QUESTION}
        )

        async def reply(body: dict[str, Any]) -> web.Response:
            if body["model"] == "eye":
                if case == "reader_error":
                    return web.json_response(
                        {"error": {"message": "private provider detail"}}, status=400
                    )
                if case == "clear_during_reader":
                    cleared = await world.client.put(
                        definition, json={"sandboxSettings": {"screenReader": None}}
                    )
                    assert cleared.is_success, cleared.text
                return web.json_response(
                    {
                        "choices": [
                            {"message": {"content": _DESCRIPTION}, "finish_reason": "stop"}
                        ],
                        "usage": {"prompt_tokens": 23, "completion_tokens": 5},
                    }
                )
            if len(world.called) == 1:
                return _calls(("look", "local_look", args))
            return _chunks({"role": "assistant", "content": "Done"}, "stop")

        world.reply[0] = reply
        previews = ScreenPreviews()
        monkeypatch.setattr("drover.worker.remote.ScreenPreviews", lambda: previews)
        broker = ConnectorBroker(app_pool, previews, DEFAULT)

        async def relay() -> None:
            job = await broker.claim(paired.identity, wait_seconds=5)
            assert job and job.kind == ("screen_tree" if case == "tree" else "screen_look")
            if case == "step_limit":
                # The primary could ask for the look. Tighten the limit before the reader can run.
                await database.execute(
                    """UPDATE bots SET run_limits='{"max_steps":1}' WHERE id=$1""", bot
                )
            image = BytesIO()
            Image.new("RGB", (16, 16), "teal").save(image, format="PNG")
            value: dict[str, str | int] = {"window": "7", "tree": _TREE}
            if case != "tree":
                value.update(width=16, height=16)
            if case == "revoke_consent":
                await database.execute(
                    "DELETE FROM connector_thread_approvals WHERE connector_id=$1",
                    paired.identity.connector_id,
                )
            await broker.result(
                paired.identity,
                job.id,
                ConnectorJobResultRequest(
                    claimId=job.claimId,
                    result=value,
                    picture=None if case == "tree" else image.getvalue(),
                ),
            )

        run = None
        if case == "recovered":
            sent = await world.client.post(
                f"{world.prefix}/threads/{thread}/messages", json={"text": _CHAT}
            )
            assert sent.status_code == 202, sent.text
            run = UUID(sent.headers["location"].rsplit("/", 1)[1])
            interrupted = asyncio.create_task(
                Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
            )
            try:
                first = await broker.claim(paired.identity, wait_seconds=5)
                assert first and first.kind == "screen_look"
            finally:
                interrupted.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await interrupted

        task = asyncio.create_task(relay())
        try:
            if run is None:
                run = await world.run(thread, _CHAT)
            else:
                assert await Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
            await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        assert "local_look" in {tool["function"]["name"] for tool in world.called[0]["tools"]}
        if case == "step_limit":
            status = await world.status(run)
            assert json.loads(status["error"])["code"] == "step_limit"
            assert [body["model"] for body in world.called] == ["local-test"]
            return

        assert (await world.status(run))["status"] == "completed"
        used_reader = case in {
            "reader",
            "recovered",
            "legacy",
            "override",
            "reader_error",
            "redact_description",
            "clear_during_reader",
        }
        primary = json.dumps(world.called[-1]["messages"])
        assert [body["model"] for body in world.called] == (
            ["local-test", "eye", "local-test"] if used_reader else ["local-test", "local-test"]
        ), primary
        assert ("image_url" in primary) is (case == "direct")
        assert (_TREE in primary) is (
            case not in {"redact_tree", "revoke_consent", "clear_during_reader"}
        )
        assert (_DESCRIPTION in primary) is (case in {"reader", "recovered", "legacy", "override"})
        if case in {"revoke_consent", "clear_during_reader"}:
            assert "Authorization changed during the call." in primary
        if case in {"nonvision_reader", "reader_error"}:
            assert "selected screen reader could not describe this picture" in primary
            assert "private provider detail" not in primary
        if case == "cleared":
            assert "Use treeOnly with a window, or choose a screen reader." in primary

        usage = await database.fetchval("SELECT usage FROM runs WHERE id=$1", run)
        assert json.loads(usage)["model_calls"] == len(world.called)
        if used_reader:
            reading = world.called[1]
            request = json.dumps(reading["messages"])
            assert [message["role"] for message in reading["messages"]] == ["system", "user"]
            assert not reading.get("tools")
            assert "image_url" in request and _QUESTION in request
            assert _CHAT not in request and _TREE not in request
            tokens = await database.fetchval(
                "SELECT input_tokens FROM usage_records WHERE run_id=$1 AND model='eye'", run
            )
            assert tokens == (None if case == "reader_error" else 23)
