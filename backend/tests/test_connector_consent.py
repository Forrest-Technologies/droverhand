"""A scoped approval is reusable only for the same audience, root, and device."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_action_screen_postgres import _DONE, Phone, _definition, _gated
from test_connectors_postgres import _paired, _seed

from drover import schema
from drover.accounts.credentials import Identity, Tickets
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.agents.governance import JsonValue
from drover.catalog import builtins
from drover.connectors import consent
from drover.connectors.broker import ConnectorBroker
from drover.connectors.consent import Computer, resolve
from drover.connectors.contracts import (
    ConnectorScreen,
    ConnectorStateRequest,
    PairConnectorRequest,
)
from drover.connectors.previews import ScreenPreviews
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT
from drover.rules import RuleBody, RuleCondition, RuleStore
from drover.worker.commands import command_routes
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


@pytest.mark.parametrize(("name", "scope"), [("local.run", "folder"), ("local.look", "screen")])
@pytest.mark.parametrize("approved", [True, False])
async def test_consent_binds_one_computer_and_scope(
    database: asyncpg.Connection, app_pool: DatabasePool, name: str, scope: str, approved: bool
) -> None:
    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    definition = next(t for t in builtins() if t.name == name)
    await database.execute(
        "UPDATE tools SET name=$2,definition_hash=$3 WHERE id=$1",
        seed.tool,
        name,
        definition.definitionHash,
    )
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.call)
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,attempt=1,lease_owner='worker',
        lease_expires_at=now()+interval '90 seconds' WHERE id=$1""",
        seed.run,
    )
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    governor = Governor(app_pool, claim)
    tools, _ = await governor.prepare()
    tool = next(t for t in tools if t.name == name.replace(".", "_"))
    assert tool.requires_approval
    request = ToolCallRequest(str(seed.run), "call", str(seed.tool), tool.name, {}, False)
    first = await governor.decide(request)
    assert not first.reuse_consent and first.arguments == {"computer": "Mac mini"}
    await governor.wait(
        ApprovalRequested("approval", "call", tool.name, json.dumps(first.arguments))
    )
    event = json.loads(
        await database.fetchval("SELECT data FROM run_events WHERE type='tool.approval_requested'")
    )
    assert event["details"][-1]["name"] == "consent"
    assert "Mac mini" in event["details"][-1]["text"]
    assert len(event["details"]) == (2 if scope == "folder" else 1)
    await governor.wait(
        ApprovalRequested("second", "second", tool.name, json.dumps(first.arguments))
    )
    store = RuleStore(DEFAULT)
    async with claim.begin(app_pool) as work:
        rule_id = await store.save(
            work,
            bot_id=seed.bot,
            actor_user_id=seed.owner,
            body=RuleBody(
                name="Always ask",
                enabled=True,
                checkpoint="before_tool",
                effect="ask",
                conditions=[RuleCondition(kind="tool_is", tools=[name])],
            ),
        )
        await work.commit()
    independent = await governor.decide(
        ToolCallRequest(str(seed.run), "independent", str(seed.tool), tool.name, {}, False)
    )
    assert independent.rule and independent.rule.id == rule_id
    await governor.wait(
        ApprovalRequested(
            "independent",
            "independent",
            tool.name,
            json.dumps(independent.arguments),
            independent.rule,
        )
    )
    assert (
        await database.fetchval(
            """SELECT count(*) FROM run_events e JOIN tool_calls c ON e.data->>'toolCallId'=c.id::text
           WHERE e.type='rule.fired' AND c.model_call_id='independent' AND e.data->>'ruleId'=$1""",
            str(rule_id),
        )
        == 1
    )
    async with claim.begin(app_pool) as work:
        assert await store.remove(work, bot_id=seed.bot, rule_id=rule_id, actor_user_id=seed.owner)
        await work.commit()
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{event['toolCallId']}/decision"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        blocked = await client.post(path, json={"approved": True, "approveFor15Minutes": True})
        assert blocked.status_code == 409
        response = await client.post(path, json={"approved": approved})
        assert response.status_code == 200, response.text
        if not approved:
            assert response.json()["lastEventSeq"] == 10
            assert (
                await database.fetchval("SELECT count(*) FROM tool_calls WHERE status='denied'")
                == 3
            )
            assert await database.fetchval("SELECT count(*) FROM connector_thread_approvals") == 0
            assert (
                await database.fetchval("SELECT count(*) FROM run_events WHERE type='tool.denied'")
                == 3
            )
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM audit_log WHERE action='connector.approval_denied'"
                )
                == 1
            )
            return
        assert response.json()["lastEventSeq"] == 9
        assert await database.fetchval(
            "SELECT array_agg(status ORDER BY model_call_id) FROM tool_calls"
        ) == ["approved", "pending_approval", "approved"]
        assert await database.fetchval(
            "SELECT array_agg(seq ORDER BY seq) FROM run_events WHERE type='tool.approved'"
        ) == [8, 9]
    assert (
        await database.fetchval(
            "SELECT scope FROM connector_thread_approvals WHERE connector_id=$1",
            paired.identity.connector_id,
        )
        == scope
    )
    assert (
        await database.fetchval("SELECT count(*) FROM audit_log WHERE action='connector.approved'")
        == 1
    )
    await database.execute("UPDATE runs SET status='running' WHERE id=$1", seed.run)
    assert (await governor.decide(request)).reuse_consent
    await database.execute("UPDATE tool_calls SET status='running' WHERE run_id=$1", seed.run)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    async with claim.begin(app_pool) as work:
        assert await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )
        other = await resolve(
            work, seed.run, "local.look" if scope == "folder" else "local.run", {}
        )
        assert other and not other.allowed
    await database.execute(
        "UPDATE threads SET audience_user_id=sys.everyone() WHERE id=$1", seed.thread
    )
    assert not (await governor.decide(request)).reuse_consent
    async with claim.begin(app_pool) as work:
        assert not await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )
    await database.execute(
        "UPDATE threads SET audience_user_id=$2 WHERE id=$1", seed.thread, seed.owner
    )
    await database.execute("DELETE FROM connector_thread_approvals")
    async with claim.begin(app_pool) as work:
        assert not await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )


async def test_shared_routine_requires_shared_folder_approval(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    schedule, message = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,
            prompt,thread_mode,enabled) VALUES($1,$2,$3,$4,'0 9 * * *','UTC','Test','same_thread',true)""",
        schedule,
        seed.space,
        seed.bot,
        seed.owner,
    )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts,schedule_id)
           VALUES($1,$2,$3,$4,1,'user',$3,'[]',$5)""",
        message,
        seed.space,
        seed.owner,
        seed.thread,
        schedule,
    )
    await database.execute(
        "UPDATE runs SET trigger='schedule',trigger_message_id=$1 WHERE id=$2", message, seed.run
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,audience_user_id,approved_by,scope)
           VALUES($1,$2,$3,$4,$5,$5,'folder')""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    async with claim.begin(app_pool) as work:
        private = await resolve(work, seed.run, "local.run", {})
        assert private and private.allowed and private.routine
        assert not await resolve(work, seed.run, "local.look", {})
    await database.execute(
        "UPDATE threads SET audience_user_id=sys.everyone() WHERE id=$1", seed.thread
    )
    async with claim.begin(app_pool) as work:
        assert not await resolve(work, seed.run, "local.run", {})
    await database.execute("UPDATE connector_thread_approvals SET approved_shared=true")
    async with claim.begin(app_pool) as work:
        shared = await resolve(work, seed.run, "local.run", {})
        assert shared and shared.allowed and shared.shared


@pytest.mark.parametrize("timed", [True, False])
async def test_timed_click(
    database: asyncpg.Connection, app_pool: DatabasePool, timed: bool
) -> None:
    name = "local.click"
    seed = await _seed(database)
    await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    definition = next(t for t in builtins() if t.name == name)
    await database.execute(
        "UPDATE tools SET name=$2,definition_hash=$3 WHERE id=$1",
        seed.tool,
        name,
        definition.definitionHash,
    )
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.call)
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,attempt=1,lease_owner='worker',
        lease_expires_at=now()+interval '90 seconds' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", seed.tool)
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    governor = Governor(app_pool, claim)
    tools, _ = await governor.prepare()
    tool = next(t for t in tools if t.name == name.replace(".", "_"))
    assert tool.requires_approval
    request = ToolCallRequest(str(seed.run), "call", str(seed.tool), tool.name, {}, False)
    first = await governor.decide(request)
    assert not first.reuse_consent and first.arguments == {"computer": "Mac mini"}
    await governor.wait(
        ApprovalRequested("approval", "call", tool.name, json.dumps(first.arguments))
    )

    event = json.loads(
        await database.fetchval("SELECT data FROM run_events WHERE type='tool.approval_requested'")
    )
    assert event.get("canApproveFor15Minutes"), event
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{event['toolCallId']}/decision"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.post(path, json={"approved": True, "approveFor15Minutes": timed})
        assert response.status_code == 200, response.text
    await database.execute("UPDATE runs SET status='running' WHERE id=$1", seed.run)
    next_click = ToolCallRequest(
        str(seed.run),
        "next",
        str(seed.tool),
        tool.name,
        {"computer": "Mac mini", "window": "other"},
        False,
    )
    assert (await governor.decide(next_click)).reuse_consent is timed
    async with claim.begin(app_pool) as work:
        other = await resolve(work, seed.run, "local.scroll", {}, timed_tool=seed.tool)
        assert other and not other.recent_screen_action
    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", seed.run)
    assert not (await governor.decide(request)).reuse_consent
    await database.execute("UPDATE runs SET tainted=false WHERE id=$1", seed.run)
    await database.execute(
        "UPDATE run_events SET created_at=now()-interval '16 minutes' WHERE type='tool.approved'"
    )
    assert not (await governor.decide(request)).reuse_consent


def _answer(kind: str, _: object) -> tuple[object, bool]:
    # A click also answers with the window it left, since the bot may look.
    return _DONE if kind == "screen_queue" else ({"done": True, "tree": "e1 Button"}, False)


@dataclass(frozen=True, slots=True)
class Turn:
    """A run in which a person has allowed clicks on their computer for fifteen minutes."""

    database: asyncpg.Connection
    phone: Phone
    governor: Governor
    click: ToolCallRequest

    async def grant(self, name: str, effect: str = "allow") -> UUID:
        seed, tool = self.phone.seed, uuid4()
        await self.database.execute(
            """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
                 definition_hash,sensitivity,state,first_seen_at,last_seen_at)
               VALUES($1,$2,'builtin',$3,'T','D','{}',$4,'read','available',now(),now())""",
            tool,
            seed.space,
            name,
            _definition(name),
        )
        await self.database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                 granted_by_user_id,is_direct) VALUES($1,$2,$3,$4,'current',$5,true)""",
            seed.space,
            seed.bot,
            tool,
            effect,
            seed.owner,
        )
        return tool

    async def call(
        self,
        name: str,
        arguments: Mapping[str, JsonValue],
        *,
        phone: Phone | None = None,
        approved: bool = False,
    ) -> None:
        """One call of a tool, answered by its computer."""
        seed, call = self.phone.seed, uuid4().hex
        tool = await self.database.fetchval("SELECT id FROM tools WHERE name=$1", name)
        self.governor.claim.calls.stored[call] = uuid4()
        request = ToolCallRequest(
            str(seed.run), call, str(tool), name.replace(".", "_"), arguments, approved
        )
        work = asyncio.create_task(self.governor.invoke(request))
        await (phone or self.phone).answer(work, _answer)
        outcome = await work
        assert not outcome.is_error, outcome.result

    async def asks(self, **arguments: JsonValue) -> bool:
        """Whether the next click is a question again. One that is not runs, and is answered."""
        decision = await self.governor.decide(
            replace(
                self.click,
                call_id=uuid4().hex,
                arguments={**self.click.arguments, **arguments},
            )
        )
        assert decision.verdict == "run", decision.reason
        if decision.reuse_consent:
            await self.call("local.click", dict(decision.arguments or {}), approved=True)
        return not decision.reuse_consent

    async def offered(self) -> bool:
        """Whether a person who is asked now may allow it for fifteen minutes."""
        call = uuid4().hex
        await self.governor.wait(
            ApprovalRequested(
                call, call, self.click.tool_name, json.dumps(dict(self.click.arguments))
            )
        )
        data = await self.database.fetchval(
            """SELECT data FROM run_events WHERE type='tool.approval_requested'
                AND data->>'callId'=$1""",
            call,
        )
        return json.loads(data).get("canApproveFor15Minutes") is True

    async def second(self, name: str, platform: str) -> Phone:
        """Another computer of the same person, approved in this conversation too."""
        seed = self.phone.seed
        service = Connectors(self.phone.pool, DEFAULT)
        pairing = await service.create_pairing(seed.space, seed.owner)
        paired = await service.pair(
            PairConnectorRequest(
                code=pairing.code,
                name=name,
                platform="browser" if platform == "browser" else "macos",
                version="1.0",
            )
        )
        await service.update_state(
            paired.identity,
            ConnectorStateRequest(
                folders=[],
                agents=[],
                version="1.0",
                allowRoutines=False,
                allowShared=False,
                browserEnabled=platform == "browser",
                screen=None
                if platform == "browser"
                else ConnectorScreen(width=1280, height=720, platform="macos"),
            ),
        )
        await self.consent(paired.identity.connector_id, "screen")
        return replace(self.phone, paired=paired)

    async def consent(self, connector: UUID, scope: str) -> None:
        seed = self.phone.seed
        await self.database.execute(
            """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
               audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,$6)""",
            seed.space,
            connector,
            seed.thread,
            seed.bot,
            seed.owner,
            scope,
        )

    async def tainted(self) -> tuple[bool, UUID | None]:
        row = await self.database.fetchrow(
            "SELECT tainted,tainted_by_screen FROM runs WHERE id=$1", self.phone.seed.run
        )
        assert row is not None
        return row["tainted"], row["tainted_by_screen"]


async def _turn(database: asyncpg.Connection, app_pool: DatabasePool) -> Turn:
    phone, governor, click = await _gated(database, app_pool, "allow")
    await database.execute(
        "UPDATE connectors SET platform='macos' WHERE id=$1", phone.paired.identity.connector_id
    )
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", phone.seed.tool)
    return Turn(database, phone, governor, click)


async def _approve(turn: Turn) -> None:
    """Hold a click, allow it for fifteen minutes, and let it run to its answer."""
    seed = turn.phone.seed
    arguments = json.dumps(dict(turn.click.arguments))
    await turn.governor.wait(
        ApprovalRequested("held", turn.click.call_id, turn.click.tool_name, arguments)
    )
    call = await turn.database.fetchval(
        "SELECT id FROM tool_calls WHERE approval_request_id='held'"
    )
    await turn.database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), turn.phone.pool),
            turn.phone.pool,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.post(
            f"/api/spaces/{seed.space}/tool-calls/{call}/decision",
            json={"approved": True, "approveFor15Minutes": True},
        )
    assert response.status_code == 200, response.text
    await turn.database.execute("UPDATE runs SET status='running' WHERE id=$1", seed.run)
    work = asyncio.create_task(turn.governor.invoke(replace(turn.click, approved=True)))
    await turn.phone.answer(work, _answer)
    outcome = await work
    assert not outcome.is_error, outcome.result


async def test_fifteen_minutes_last_through_the_answers_of_that_screen(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    turn = await _turn(database, app_pool)
    connector = turn.phone.paired.identity.connector_id
    # The bot looks before it acts, so the option must be there after a look has answered.
    await turn.call("local.look", {"computer": "Mac mini", "window": "7", "treeOnly": True})
    assert await turn.tainted() == (True, connector)
    assert await turn.offered()
    await _approve(turn)
    for _ in range(3):
        assert not await turn.asks()
        await turn.call("local.look", {"computer": "Mac mini", "window": "7", "treeOnly": True})
    # The run is still a tainted one for everything else that asks.
    assert await turn.tainted() == (True, connector)
    # The time runs from the answer. The clicks since then did not move it.
    await database.execute(
        "UPDATE run_events SET created_at=now()-interval '16 minutes' WHERE type='tool.approved'"
    )
    assert await turn.asks()


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize(
    "source",
    ["anything else", "clipboard", "notifications", "folder", "another computer", "browser"],
)
async def test_anything_but_that_screen_brings_the_question_back(
    database: asyncpg.Connection, app_pool: DatabasePool, source: str, first: bool
) -> None:
    turn = await _turn(database, app_pool)
    if not first:
        await _approve(turn)
        assert not await turn.asks()

    match source:
        case "anything else":
            # A web page, a file, a mention or a skill: each marks the run by itself.
            await database.execute("UPDATE runs SET tainted=true WHERE id=$1", turn.phone.seed.run)
        case "clipboard" | "notifications":
            name = "local.clipboard_read" if source == "clipboard" else "local.notifications"
            await turn.grant(name)
            await turn.call(name, {"computer": "Mac mini"})
        case "folder":
            await turn.grant("local.list_files")
            await turn.consent(turn.phone.paired.identity.connector_id, "folder")
            await turn.call("local.list_files", {"computer": "Mac mini", "path": "/work"})
        case "another computer":
            other = await turn.second("Laptop", "macos")
            look: dict[str, JsonValue] = {"computer": "Laptop", "window": "7", "treeOnly": True}
            await turn.call("local.look", look, phone=other)
        case "browser":
            other = await turn.second("Chromium", "browser")
            await turn.grant("local.browser")
            read: dict[str, JsonValue] = {"computer": "Chromium", "action": "read", "tab": 7}
            await turn.call("local.browser", read, phone=other)

    assert await turn.asks() and not await turn.offered()
    # What the screen shows afterwards does not wash it off.
    await turn.call("local.look", {"computer": "Mac mini", "window": "7", "treeOnly": True})
    assert (await turn.tainted())[0] and await turn.asks() and not await turn.offered()


async def test_fifteen_minutes_are_for_one_computer_tool_run_and_person(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    turn = await _turn(database, app_pool)
    seed = turn.phone.seed
    await _approve(turn)
    laptop = await turn.second("Laptop", "macos")
    await turn.grant("local.scroll", "ask")
    assert not await turn.asks()
    assert await turn.asks(computer="Laptop")
    tool = await database.fetchval("SELECT id FROM tools WHERE name='local.scroll'")
    scroll = await turn.governor.decide(
        replace(turn.click, call_id="scroll", tool_id=str(tool), tool_name="local_scroll")
    )
    assert scroll.verdict == "run" and not scroll.reuse_consent
    await database.execute(
        "UPDATE tool_calls SET decided_by_user_id=$1 WHERE approval_request_id='held'", seed.other
    )
    assert await turn.asks()
    await database.execute(
        "UPDATE tool_calls SET decided_by_user_id=$1 WHERE approval_request_id='held'", seed.owner
    )
    assert not await turn.asks()
    # The screen of another computer is no screen of this one, also when it is the only taint.
    await database.execute("UPDATE runs SET tainted=false WHERE id=$1", seed.run)
    look: dict[str, JsonValue] = {"computer": "Laptop", "window": "7", "treeOnly": True}
    await turn.call("local.look", look, phone=laptop)
    assert await turn.tainted() == (True, laptop.paired.identity.connector_id)
    assert await turn.asks()
    run = uuid4()
    await database.execute("UPDATE runs SET status='completed' WHERE id=$1", seed.run)
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
             depth,status,tainted,attempt,last_event_seq,lease_owner,lease_expires_at)
           SELECT $2,space_id,thread_id,bot_id,principal_user_id,trigger,$2,0,'running',false,1,0,
             lease_owner,lease_expires_at FROM runs WHERE id=$1""",
        seed.run,
        run,
    )
    later = Governor(app_pool, replace(turn.governor.claim, run=run))
    again = await later.decide(replace(turn.click, run_id=str(run), call_id="later"))
    assert again.verdict == "run" and not again.reuse_consent


async def test_a_run_tainted_before_the_upgrade_is_tainted_by_something_else(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    turn = await _turn(database, app_pool)
    step = next(s for s in schema._PYTHON_STEPS if s.name == "20261226100000_ScreenTaint")
    await database.execute(
        """DROP TRIGGER trg_runs_forget_screen_taint ON runs;
           ALTER TABLE runs DROP COLUMN tainted_by_screen;
           UPDATE runs SET tainted=true;
           DELETE FROM sys.python_migrations WHERE migration_id='20261226100000_ScreenTaint'"""
    )
    await database.execute("SET ROLE drover_owner")
    await schema.migrate(database)
    # It can run again, as every step of this server can.
    await database.execute(step.statements[0])
    await database.execute("RESET ROLE")
    assert await turn.tainted() == (True, None)
    await turn.call("local.look", {"computer": "Mac mini", "window": "7", "treeOnly": True})
    assert await turn.tainted() == (True, None) and not await turn.offered()


async def test_an_approval_waits_a_moment_for_a_computer_in_use(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    turn = await _turn(database, app_pool)
    async with database.transaction():
        # Its poll, heartbeat or answer holds the computer's row while the person presses.
        await database.execute("SELECT 1 FROM connectors FOR UPDATE")
        held = asyncio.create_task(_hold(turn))
        await asyncio.sleep(0.2)
        assert not held.done()
    assert await asyncio.wait_for(held, 5)
    # A computer that is gone is not waited for.
    await database.execute("DELETE FROM connectors")
    assert not await asyncio.wait_for(_hold(turn), 0.4)


async def _hold(turn: Turn) -> bool:
    connector = turn.phone.paired.identity.connector_id
    target = Computer(connector, "Mac mini", "screen", False, False, True, "Helper", False)
    async with turn.governor.claim.begin(turn.phone.pool) as work:
        return await consent._hold(work, target)
