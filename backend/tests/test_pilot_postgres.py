from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import asyncpg
from cryptography.fernet import Fernet
from test_connectors_postgres import _paired, _seed

from drover.accounts.credentials import Tickets
from drover.connectors.broker import ConnectorBroker
from drover.connectors.contracts import ConnectorJobResultRequest
from drover.connectors.pilot import (
    PilotAction,
    PilotComputer,
    PilotContext,
    PreparedPilot,
    _BrokerTransport,
    _DatabaseAuthority,
)
from drover.connectors.pilot_plan import PilotPlan
from drover.connectors.previews import ScreenPreviews
from drover.data import DatabasePool
from drover.decisions.service import Decisions
from drover.policy import DEFAULT


async def test_pilot_queue_dispatches_through_cross_process_broker_contract(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    await database.execute(
        "UPDATE tools SET name='local.pilot',sensitivity='critical' WHERE id=$1", seed.tool
    )
    await database.execute(
        """UPDATE tool_calls SET tool_name='local.pilot',status='running'
             WHERE id=$1""",
        seed.call,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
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
        "settleMs": 0,
        "picture": False,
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
