from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from test_connectors_postgres import _paired, _seed

from drover.accounts.credentials import Tickets
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker
from drover.connectors.contracts import (
    ConnectorJobResultRequest,
    ConnectorStateRequest,
    PairConnectorRequest,
)
from drover.connectors.pilot import (
    LocalPilot,
    PilotAction,
    PilotComputer,
    PilotContext,
    PreparedPilot,
    _BrokerTransport,
    _DatabaseAuthority,
)
from drover.connectors.pilot_plan import PilotPlan, PilotPlanError
from drover.connectors.previews import ScreenPreviews
from drover.connectors.service import Connectors, PairedConnector
from drover.data import DatabasePool
from drover.decisions.service import Decisions
from drover.policy import DEFAULT
from drover.worker.browser_pilot import prepare_browser_pilot
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


# The reference writes the model's name into the row and reads either (RunContext.NewToolCallRow).
@pytest.mark.parametrize("stored", ["local.pilot", "local_pilot"])
async def test_pilot_queue_dispatches_through_cross_process_broker_contract(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, stored: str
) -> None:
    seed = await _seed(database)
    pilot_id = uuid4()
    definitions = {t.name: t.definitionHash for t in builtins()}
    await database.execute(
        """UPDATE tools SET name='local.look',definition_hash=$2 WHERE id=$1""",
        seed.tool,
        definitions["local.look"],
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','local.pilot','Pilot','Pilot','{}',
           $3,'critical','available',now(),now())""",
        pilot_id,
        seed.space,
        definitions["local.pilot"],
    )
    await database.execute(
        """UPDATE tool_calls SET tool_name=$3,tool_id=$2,status='running'
             WHERE id=$1""",
        seed.call,
        pilot_id,
        stored,
    )
    await database.execute(
        """INSERT INTO decision_connections (id,space_id,kind,model,status)
            VALUES($1,$2,'typesafe','test','ready')""",
        uuid4(),
        seed.space,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
           audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,$6)""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
        "screen",
    )
    claim = Claim(
        seed.run, seed.space, seed.owner, "worker-1", 1, seed.thread, seed.bot, seed.owner
    )
    governor = Governor(app_pool, claim)
    async with claim.begin(app_pool) as work:
        assert "local_pilot" not in await governor.grants(work)
    await database.execute(
        """UPDATE spaces SET settings='{"fast_computer_use":true}' WHERE id=$1""", seed.space
    )
    async with claim.begin(app_pool) as work:
        grants = await governor.grants(work)
        assert grants["local_pilot"].id == pilot_id
        assert grants["local_pilot"].effect == grants["local_look"].effect
    worker_previews = ScreenPreviews()
    api_previews = ScreenPreviews()
    worker_broker = ConnectorBroker(app_pool, worker_previews)
    api_broker = ConnectorBroker(app_pool, api_previews)
    context = PilotContext(
        seed.space,
        seed.owner,
        seed.owner,
        seed.bot,
        seed.thread,
        seed.run,
        seed.call,
        "worker-1",
        1,
    )
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "click twice",
            "steps": [
                {"intent": "one", "do": "tap", "on": "One", "routine": True},
                {"intent": "two", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    transport = _BrokerTransport(
        worker_broker,
        PreparedPilot(
            context,
            plan,
            PilotComputer(paired.identity.connector_id, "Mac mini", "macos", "Helper"),
        ),
    )
    pending = asyncio.create_task(
        transport.batch(
            "window-1",
            (
                PilotAction("local.click", {"do": "click", "on": "One"}),
                PilotAction("local.click", {"do": "click", "on": "Two"}),
            ),
        )
    )
    assignment = None
    for _ in range(100):
        assignment = await api_broker.claim(paired.identity, wait_seconds=0.02)
        if assignment is not None:
            break
        await asyncio.sleep(0.01)
    assert assignment is not None
    assert assignment.kind == "screen_queue"
    assert assignment.request == {
        "run": seed.run.hex,
        "conversation": seed.thread.hex,
        "window": "window-1",
        "steps": [
            {"do": "click", "on": "One"},
            {"do": "click", "on": "Two"},
        ],
        "bot": "Helper",
        "settleMs": 250,
        "picture": False,
        "frame": True,
    }
    picture = b"\x89PNG\r\n\x1a\nfixture"
    await api_broker.result(
        paired.identity,
        assignment.id,
        ConnectorJobResultRequest(
            claimId=assignment.claimId,
            result={"ran": 2, "stop": "done", "tree": "[done] Complete"},
            picture=picture,
        ),
    )
    result = await pending
    assert result.done and result.ran == 2
    assert api_previews.read(seed.space, seed.owner, seed.call) == picture
    assert worker_previews.read(seed.space, seed.owner, seed.call) is None
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM connector_jobs WHERE tool_call_id=$1)", seed.call
    )

    authority = _DatabaseAuthority(
        app_pool,
        PreparedPilot(
            context,
            plan,
            PilotComputer(paired.identity.connector_id, "Mac mini", "macos", "Helper"),
        ),
        DEFAULT,
        Decisions(app_pool, DEFAULT, None, seed.space, seed.owner),
    )
    assert await authority.interrupted() is None
    await database.execute("DELETE FROM tool_grants WHERE tool_id=$1", seed.tool)
    async with claim.begin(app_pool) as work:
        assert "local_pilot" not in await governor.grants(work)
        assert not await api_broker._authorized(
            work.connection, seed.call, paired.identity.connector_id, False
        )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,author_user_id,
             parts,steers) VALUES($1,$2,$3,$4,'user',$3,'[]'::jsonb,true)""",
        uuid4(),
        seed.space,
        seed.owner,
        seed.thread,
    )
    assert await authority.interrupted() == "steered"
    await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", seed.run)
    assert await authority.interrupted() == "device_gone"


async def test_browser_only_authority_is_bound_to_the_selected_tab_and_live_grant(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    args = {
        "action": "pilot",
        "tab": 7,
        "plan": {
            "goal": "one click",
            "steps": [{"intent": "one", "do": "tap", "on": "One", "routine": True}],
        },
    }
    await database.execute(
        "UPDATE tools SET name='local.browser', definition_hash=$2 WHERE id=$1",
        seed.tool,
        next(t.definitionHash for t in builtins() if t.name == "local.browser"),
    )
    await database.execute(
        "UPDATE tool_calls SET tool_name='local_browser',arguments=$2::jsonb,status='running' WHERE id=$1",
        seed.call,
        json.dumps(args),
    )
    await database.execute(
        "INSERT INTO decision_connections (id,space_id,kind,model,status) VALUES($1,$2,'typesafe','test','ready')",
        uuid4(),
        seed.space,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    await database.execute(
        """UPDATE spaces SET settings='{"fast_computer_use":true}' WHERE id=$1""", seed.space
    )
    service = Connectors(app_pool, DEFAULT)
    pairing = await service.create_pairing(seed.space, seed.owner)
    paired = await service.pair(
        PairConnectorRequest(
            code=pairing.code, name="Chromium", platform="browser", version="1.0.7"
        )
    )
    await service.update_state(
        paired.identity,
        ConnectorStateRequest(
            folders=[],
            agents=[],
            version="1.0.7",
            allowRoutines=False,
            allowShared=False,
            browserEnabled=True,
        ),
    )
    context = PilotContext(
        seed.space,
        seed.owner,
        seed.owner,
        seed.bot,
        seed.thread,
        seed.run,
        seed.call,
        "worker-1",
        1,
    )
    claim = Claim(
        seed.run, seed.space, seed.owner, "worker-1", 1, seed.thread, seed.bot, seed.owner
    )
    async with claim.begin(app_pool) as work:
        governor = Governor(app_pool, claim)
        grants = await governor.grants(work)
        assert "local_browser" in grants and "local_pilot" not in grants
        assert governor.browser_pilot_ready
        assert governor.browser_names == ("Chromium",)
        prepared = await prepare_browser_pilot(work, context, args, DEFAULT)
    authority = _DatabaseAuthority(
        app_pool, prepared, DEFAULT, Decisions(app_pool, DEFAULT, None, seed.space, seed.owner)
    )
    click = (("local.click", {"do": "click", "on": "One"}),)
    assert await authority.check(click) == ("allow",)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    pilot = LocalPilot(app_pool, broker, DEFAULT, None)
    async with asyncio.TaskGroup() as group:
        pending = group.create_task(pilot.invoke(prepared))
        job = await broker.claim(paired.identity, wait_seconds=2)
        assert job is not None and job.kind == "browser"
        assert isinstance(job.request, dict) and job.request["tab"] == 7
        assert "plan" not in job.request and "goal" not in job.request
        await broker.result(
            paired.identity,
            job.id,
            ConnectorJobResultRequest(
                claimId=job.claimId, result={"ran": 1, "stop": "done", "tree": "ok"}
            ),
        )
    outcome = pending.result()
    assert not outcome.is_error and isinstance(outcome.result, dict)
    assert outcome.result["reason"] == "done" and outcome.result["actions"] == 1
    lost = await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "browser",
        {"action": "pilot", "tab": 7, "steps": [{"do": "click", "on": "One"}]},
        bot_id=seed.bot,
    )
    claimed = await broker.claim(paired.identity, wait_seconds=0.2)
    assert claimed is not None and claimed.id == lost
    await database.execute(
        "UPDATE connector_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=$1", lost
    )
    assert await broker.claim(paired.identity, wait_seconds=0.05) is None
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM connector_jobs WHERE id=$1)", lost
    )
    await broker.queue(
        seed.space,
        seed.owner,
        paired.identity.connector_id,
        seed.call,
        "browser",
        {"action": "pilot", "tab": 8, "steps": []},
        bot_id=seed.bot,
    )
    assert await broker.claim(paired.identity, wait_seconds=0.05) is None
    await database.execute(
        """UPDATE tool_calls SET arguments=jsonb_set(arguments,'{tab}','8') WHERE id=$1""",
        seed.call,
    )
    assert await authority.check(click) == ("refuse",)
    await database.execute(
        "UPDATE tool_calls SET arguments=$2::jsonb WHERE id=$1", seed.call, json.dumps(args)
    )
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", seed.tool)
    async with claim.begin(app_pool) as work:
        assert "local_browser" in await governor.grants(work)
        assert not governor.browser_pilot_ready
        with pytest.raises(PilotPlanError):
            await prepare_browser_pilot(work, context, args, DEFAULT)
    await database.execute("UPDATE tool_grants SET effect='allow' WHERE tool_id=$1", seed.tool)
    async with asyncio.TaskGroup() as group:
        paused = group.create_task(pilot.invoke(prepared))
        active = await broker.claim(paired.identity, wait_seconds=2)
        assert active and active.kind == "browser"
        await service.update_state(
            paired.identity,
            ConnectorStateRequest(
                folders=[],
                agents=[],
                version="1.0.7",
                allowRoutines=False,
                allowShared=False,
                browserEnabled=False,
            ),
        )
    stopped = paused.result().result
    assert isinstance(stopped, dict) and stopped["reason"] == "person_took_over"
    await database.execute("DELETE FROM tool_grants WHERE tool_id=$1", seed.tool)
    assert await authority.check(click) == ("refuse",)


async def _mobile_browser(app_pool: DatabasePool, space: UUID, owner: UUID) -> PairedConnector:
    service = Connectors(app_pool, DEFAULT)
    pairing = await service.create_pairing(space, owner)
    paired = await service.pair(
        PairConnectorRequest(code=pairing.code, name="Mobile", platform="browser", version="1.0.8")
    )
    await service.update_state(
        paired.identity,
        ConnectorStateRequest(
            folders=[],
            agents=[],
            version="1.0.8",
            allowRoutines=False,
            allowShared=False,
            browserEnabled=True,
        ),
    )
    return paired


@pytest.mark.parametrize("action", ["tabs", "open", "read", "screenshot"])
async def test_browser_action_round_trip(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, action: str
) -> None:
    from io import BytesIO

    from PIL import Image

    from drover.connectors.execution import ConnectorCall, ConnectorExecution

    seed = await _seed(database)
    args: dict[str, object] = {"action": action, "computer": "Mobile"}
    if action == "open":
        args["url"] = "https://example.test/"
    elif action != "tabs":
        args["tab"] = 7
    if action == "screenshot":
        args["question"] = "Which heading is visible?"
    await database.execute("UPDATE tools SET name='local.browser' WHERE id=$1", seed.tool)
    await database.execute(
        "UPDATE tool_calls SET tool_name='local_browser',arguments=$2::jsonb,status='running' WHERE id=$1",
        seed.call,
        json.dumps(args),
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    paired = await _mobile_browser(app_pool, seed.space, seed.owner)
    broker = ConnectorBroker(app_pool, ScreenPreviews(), DEFAULT)
    call = ConnectorCall(
        seed.space,
        seed.owner,
        seed.owner,
        seed.run,
        seed.thread,
        seed.bot,
        seed.call,
        "local.browser",
        args,
        wait_seconds=5,
    )
    pending = asyncio.create_task(ConnectorExecution(app_pool, broker).execute(call))
    job = await broker.claim(paired.identity, wait_seconds=3)
    assert job and job.kind == "browser"
    assert job.request == {
        **{k: v for k, v in args.items() if k not in ("computer", "question")},
        "bot": "Helper",
        "botId": str(seed.bot),
        "run": str(seed.run),
        "conversation": str(seed.thread),
        **({} if action == "tabs" else {"frame": True}),
    }
    image = BytesIO()
    Image.new("RGB", (3, 2)).save(image, format="PNG")
    frame = image.getvalue() if action == "screenshot" else None
    await broker.result(
        paired.identity,
        job.id,
        ConnectorJobResultRequest(
            claimId=job.claimId, result={"cssWidth": 6, "cssHeight": 4}, picture=frame
        ),
    )
    result = await pending
    assert not result.is_error
    if frame:
        assert result.picture == (frame, "image/png")
        assert result.result == {
            "computer": "Mobile",
            "width": 3,
            "height": 2,
            "cssWidth": 6,
            "cssHeight": 4,
        }
    else:
        assert result.picture is None


async def test_upgraded_space_offers_the_granted_browser_alongside_phone_tools(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from test_cleared_at_postgres import _thread
    from test_run_shaping_postgres import _world

    async with _world(database, app_pool) as world:
        owner = await database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1", world.space
        )
        browser = await database.fetchval(
            """UPDATE tools SET definition_hash='previous',input_schema='{}'
               WHERE space_id=$1 AND name='local.browser' RETURNING id""",
            world.space,
        )
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
               SELECT space_id,$1,id,'allow','current',$2 FROM tools
               WHERE space_id=$3 AND name IN ('local.browser','local.open','local.windows')""",
            UUID(world.bot),
            owner,
            world.space,
        )
        await _mobile_browser(app_pool, world.space, owner)
        thread = await _thread(world)
        run = await world.run(thread, "Use the paired browser")
        assert (await world.status(run))["status"] == "completed"
        offered = {t["function"]["name"]: t["function"] for t in world.called[-1]["tools"]}
        assert {"local_open", "local_windows"} <= offered.keys()
        assert "local_browser" in offered
        assert any(
            "call local_browser directly" in message["content"]
            for message in world.called[-1]["messages"]
            if message["role"] == "system"
        )
        properties = offered["local_browser"]["parameters"]["properties"]
        assert properties["computer"]["enum"] == ["Mobile"]
        assert "tabs" in properties["action"]["enum"]
        assert await database.fetchval(
            "SELECT definition_hash FROM tools WHERE id=$1", browser
        ) == next(t.definitionHash for t in builtins() if t.name == "local.browser")

        await database.execute("DELETE FROM tool_grants WHERE tool_id=$1", browser)
        revoked = await world.run(thread, "Use the paired browser again")
        assert (await world.status(revoked))["status"] == "completed"
        assert any(
            "Never substitute device control" in message["content"]
            for message in world.called[-1]["messages"]
            if message["role"] == "system"
        )
        assert "local_browser" not in {t["function"]["name"] for t in world.called[-1]["tools"]}


async def test_allowed_browser_does_not_ask_after_its_first_result(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    from test_cleared_at_postgres import _script, _thread
    from test_event_parity_runs_postgres import _calls
    from test_run_shaping_postgres import _world

    async with _world(database, app_pool) as world:
        owner = await database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1", world.space
        )
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id,is_direct)
           SELECT space_id,$1,id,'allow','current',$2,true FROM tools WHERE name='local.browser' AND space_id=$3""",
            UUID(world.bot),
            owner,
            world.space,
        )
        paired = await _mobile_browser(app_pool, world.space, owner)
        broker = ConnectorBroker(app_pool, ScreenPreviews(), DEFAULT)
        world.reply[0] = _script(
            _calls(("one", "local_browser", {"computer": "Mobile", "action": "tabs"})),
            _calls(
                (
                    "two",
                    "local_browser",
                    {"computer": "Mobile", "action": "open", "url": "https://example.test/"},
                )
            ),
        )

        async def relay() -> list[str]:
            actions: list[str] = []
            for _ in range(2):
                job = await broker.claim(paired.identity, wait_seconds=4)
                if not job:
                    break
                assert isinstance(job.request, dict)
                actions.append(job.request["action"])
                await broker.result(
                    paired.identity,
                    job.id,
                    ConnectorJobResultRequest(claimId=job.claimId, result={"tabs": []}),
                )
            return actions

        task = asyncio.create_task(relay())
        try:
            run = await world.run(await _thread(world), "Open a page in the paired browser")
            assert (await world.status(run))["status"] == "completed"
            assert await task == ["tabs", "open"]
            assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run)
            assert not await database.fetchval(
                "SELECT 1 FROM run_events WHERE run_id=$1 AND type='tool.approval_requested'", run
            )
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        await database.execute(
            "UPDATE tool_grants SET effect='ask' WHERE bot_id=$1 AND tool_id IN (SELECT id FROM tools WHERE name='local.browser')",
            UUID(world.bot),
        )
        world.reply[0] = _script(
            _calls(("three", "local_browser", {"computer": "Mobile", "action": "tabs"}))
        )
        asked = await world.run(await _thread(world), "List tabs")
        assert (await world.status(asked))["status"] == "waiting"
        assert (
            await database.fetchval("SELECT status FROM tool_calls WHERE run_id=$1", asked)
            == "pending_approval"
        )


@pytest.mark.parametrize("legacy", [False, True])
async def test_browser_screenshot_follows_the_saved_screen_reader(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    legacy: bool,
) -> None:
    from io import BytesIO

    from PIL import Image
    from test_cleared_at_postgres import _script, _thread
    from test_event_parity_runs_postgres import _calls
    from test_run_shaping_postgres import _world

    async with _world(database, app_pool) as world:
        owner = await database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1", world.space
        )
        bot = UUID(world.bot)
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1", bot
        )
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                   granted_by_user_id,is_direct)
               SELECT space_id,$1,id,'allow','current',$2,true FROM tools
               WHERE name='local.browser' AND space_id=$3""",
            bot,
            owner,
            world.space,
        )
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
                 capabilities,state,last_seen_at)
               VALUES($1,$2,'eye','Eye','{"vision":true}','available',now())""",
            world.space,
            connection,
        )
        paired = await _mobile_browser(app_pool, world.space, owner)
        definition = f"{world.prefix}/bots/{world.bot}/definition"
        reader = {"modelConnectionId": str(connection), "model": "eye"}
        saved = await world.client.put(
            definition, json={"sandboxSettings": {"screenReader": reader}}
        )
        assert saved.is_success, saved.text
        if legacy:
            await database.execute(
                """UPDATE bots SET sandbox_settings=(sandbox_settings-'screen_reader')
                   ||jsonb_build_object('screenReader',$2::jsonb) WHERE id=$1""",
                bot,
                json.dumps(reader),
            )
        thread = await _thread(world)

        def screenshot_offered() -> bool:
            for tool in world.called[-1]["tools"]:
                if tool["function"]["name"] == "local_browser":
                    enum = tool["function"]["parameters"]["properties"]["action"]["enum"]
                    return "screenshot" in enum
            pytest.fail("The paired browser was not offered")

        text_run = await world.run(thread, "Use the paired browser with my text model")
        assert (await world.status(text_run))["status"] == "completed"
        assert not screenshot_offered()

        await database.execute(
            """UPDATE model_catalog SET operator_capabilities='{"vision":true}'
               WHERE model_connection_id=$1 AND model='local-test'""",
            connection,
        )
        vision_run = await world.run(thread, "Use the paired browser with my vision model")
        assert (await world.status(vision_run))["status"] == "completed"
        assert not screenshot_offered()

        cleared = await world.client.put(
            definition, json={"sandboxSettings": {"screenReader": None}}
        )
        assert cleared.is_success, cleared.text
        world.reply[0] = _script(
            _calls(
                (
                    "picture",
                    "local_browser",
                    {"computer": "Mobile", "action": "screenshot", "tab": 3},
                )
            )
        )
        previews = ScreenPreviews()
        monkeypatch.setattr("drover.worker.remote.ScreenPreviews", lambda: previews)
        broker = ConnectorBroker(app_pool, previews, DEFAULT)

        async def relay() -> None:
            job = await broker.claim(paired.identity, wait_seconds=5)
            assert job and job.kind == "browser"
            assert isinstance(job.request, dict) and job.request["action"] == "screenshot"
            image = BytesIO()
            Image.new("RGB", (3, 2), "teal").save(image, format="PNG")
            await broker.result(
                paired.identity,
                job.id,
                ConnectorJobResultRequest(
                    claimId=job.claimId,
                    result={"cssWidth": 6, "cssHeight": 4},
                    picture=image.getvalue(),
                ),
            )

        task = asyncio.create_task(relay())
        try:
            restored = await world.run(thread, "Take a browser screenshot")
            assert (await world.status(restored))["status"] == "completed"
            await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert screenshot_offered()
        assert [body["model"] for body in world.called] == ["local-test"] * 4
        assert "image_url" in json.dumps(world.called[-1]["messages"])
        assert "image_url" not in json.dumps(world.called[:-1])
