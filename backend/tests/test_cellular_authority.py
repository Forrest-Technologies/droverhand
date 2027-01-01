"""A cellular call ends when its authority does: scripted phone socket, fake live wire, real rows.

The two-second watch is driven by an injected pause, so no test waits on the wall clock.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import aiohttp
import asyncpg
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope
from test_voice_postgres import _seed

from drover.accounts.credentials import Tickets
from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.connectors.contracts import PairConnectorRequest
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.providers import ProviderConfig
from drover.vault import Vault
from drover.voice import realtime
from drover.voice.cellular import (
    CellularQueue,
    CellularRefused,
    CellularStanding,
    _wire,
    cellular_routes,
)
from drover.voice.contracts import CellularPoll
from drover.voice.protocols import CellularOffer, LiveCallInput, PhoneCallRequest
from drover.voice.realtime import (
    END_CELLULAR_CALL,
    GeminiRealtimeWire,
    OpenAIRealtimeWire,
    RealtimeCallProvider,
    RealtimeCellularSession,
    RealtimePlan,
    RealtimeResolver,
    RealtimeTool,
)
from drover.voice.tools import PhoneToolContext

_FRAME = 960
_PATH = "/api/connector/cellular/v1/call"
_END_TOOL = RealtimeTool(
    END_CELLULAR_CALL,
    "Disconnect this call after your brief farewell, a refusal or a request to stop. "
    "No permission is needed to hang up.",
    {"type": "object", "properties": {}, "additionalProperties": False},
)


def _audio(samples: bytes) -> Mapping[str, object]:
    return {
        "type": "response.output_audio.delta",
        "delta": base64.b64encode(samples).decode("ascii"),
    }


def _tool(name: str, arguments: str) -> Mapping[str, object]:
    return {
        "type": "response.function_call_arguments.done",
        "call_id": "finish",
        "name": name,
        "arguments": arguments,
    }


class Wire:
    def __init__(self) -> None:
        self.events: asyncio.Queue[Mapping[str, object] | None] = asyncio.Queue()
        self.sent: list[Mapping[str, object]] = []
        self.plan: RealtimePlan | None = None
        self.closed = False

    async def open(self, plan: RealtimePlan) -> Wire:
        self.plan = plan
        return self

    async def send(self, value: Mapping[str, object]) -> None:
        self.sent.append(value)

    async def receive(self) -> Mapping[str, object] | None:
        return await self.events.get()

    async def close(self) -> None:
        self.closed = True


class Ticks:
    """The watch's clock: a pause ends when the test says two seconds passed, never by itself."""

    def __init__(self) -> None:
        self.intervals: list[float] = []
        self._due: asyncio.Queue[None] = asyncio.Queue()
        self._waiting = asyncio.Condition()

    async def pause(self, seconds: float) -> None:
        async with self._waiting:
            self.intervals.append(seconds)
            self._waiting.notify_all()
        await self._due.get()

    async def until_waiting(self, count: int) -> None:
        """Returns once the watch finished a check and began waiting out its next interval."""
        async with asyncio.timeout(5), self._waiting:
            await self._waiting.wait_for(lambda: len(self.intervals) >= count)

    def pass_one(self) -> None:
        self._due.put_nowait(None)


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


class Phone:
    """The handset's side of the socket: what it sent is scripted, what it got is recorded."""

    def __init__(self, token: str) -> None:
        self.inputs: asyncio.Queue[Message] = asyncio.Queue()
        self.sent: list[Message] = []
        self._changed = asyncio.Condition()
        self._token = token
        self.inputs.put_nowait({"type": "websocket.connect"})

    async def _send(self, message: Message) -> None:
        async with self._changed:
            self.sent.append(message)
            self._changed.notify_all()

    def say(self, data: bytes) -> None:
        self.inputs.put_nowait({"type": "websocket.receive", "bytes": data})

    def offer(self, offer: CellularOffer) -> None:
        self.inputs.put_nowait(
            {"type": "websocket.receive", "text": json.dumps(_wire(offer), default=str)}
        )

    def hang_up(self) -> None:
        self.inputs.put_nowait({"type": "websocket.disconnect", "code": 1000})

    @property
    def received(self) -> list[bytes]:
        return [message["bytes"] for message in self.sent if message.get("bytes")]

    async def until(self, wanted: Callable[[], bool]) -> None:
        async with asyncio.timeout(5), self._changed:
            await self._changed.wait_for(wanted)

    def serve(
        self, app: FastAPI, headers: tuple[tuple[bytes, bytes], ...] = (), *, path: str = _PATH
    ) -> asyncio.Task[None]:
        scope: Scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "scheme": "wss",
            "headers": [
                (b"host", b"app.example.test"),
                (b"authorization", f"Bearer {self._token}".encode()),
                *headers,
            ],
            "subprotocols": [],
        }
        return asyncio.create_task(app(scope, self.inputs.get, self._send))


@dataclass(slots=True)
class World:
    database: asyncpg.Connection[Any]
    space: UUID
    user: UUID
    bot: UUID
    run: UUID
    grant_tool: UUID
    identity: ConnectorIdentity
    connectors: Connectors
    policy_values: dict[str, str]
    clock: Clock
    queue: CellularQueue
    wire: Wire
    ticks: Ticks
    resolver: RealtimeResolver
    app: FastAPI
    phone: Phone
    context: PhoneToolContext
    connection: UUID

    async def place(self) -> CellularOffer:
        await self.queue.tool_place(
            self.context,
            PhoneCallRequest("+14155550123", "Ask for the opening hours.", None, 2, None),
            self.connection,
            "gemini-live",
            "Kore",
        )
        offer = await self.queue.pending(self.identity)
        assert offer is not None
        return offer

    async def status(self) -> str:
        return (
            await self.queue.tool_read(self.context, f"sim-{self.context.tool_call.hex}")
        ).status

    async def answered(self, offer: CellularOffer) -> asyncio.Task[None]:
        """Dials, answers and proves audio flows both ways before anything is revoked."""
        self.phone.offer(offer)
        serving = self.phone.serve(self.app)
        await self.phone.until(lambda: b"\x02" in self.phone.received)
        self.phone.say(b"\x03")
        await self.phone.until(lambda: b"\x04" in self.phone.received)
        self.wire.events.put_nowait(_audio(b"a" * _FRAME))
        await self.phone.until(lambda: b"a" * _FRAME in self.phone.received)
        return serving


async def _world(database: asyncpg.Connection[Any], app_pool: DatabasePool) -> World:
    owner, _, space, connection, _ = await _seed(database, app_pool)
    bot, thread, run = uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Caller','caller','','',$3,'gemini-live','none','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$2,0)""",
        space,
        bot,
    )
    # Creating the space seeded its built-in tools: the grant below is for that very row.
    tool = cast(
        UUID,
        await database.fetchval(
            """SELECT id FROM tools WHERE space_id=$1 AND name='phone.call'
                AND source_kind='builtin' AND state='available'""",
            space,
        ),
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,is_direct,
                                   granted_by_user_id)
           VALUES($1,$2,$3,'allow','current',false,$4)""",
        space,
        bot,
        tool,
        owner.user_id,
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
                               last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        thread,
        space,
        owner.user_id,
        bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
                            depth,status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0)""",
        run,
        space,
        thread,
        bot,
        owner.user_id,
    )
    connectors = Connectors(app_pool, DEFAULT)
    pairing = await connectors.create_pairing(space, owner.user_id)
    paired = await connectors.pair(
        PairConnectorRequest(code=pairing.code, name="Phone", platform="android", version="1")
    )
    tickets = Tickets([Fernet.generate_key()])
    authentication = ConnectorAuthentication(app_pool, tickets)
    values = dict(DEFAULT.values)
    policy = Policy(DEFAULT.preset, values, DEFAULT.terms)
    clock, wire, ticks = Clock(), Wire(), Ticks()
    queue = CellularQueue(policy, clock)
    resolver = RealtimeResolver(app_pool, Vault([Fernet.generate_key()[:32]]), policy)
    queue.bind_reach(resolver.cellular_reach)
    session = RealtimeCellularSession(resolver, wire.open, queue)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(cellular_routes(authentication, queue, session, policy, ticks.pause))
    await queue.poll(paired.identity, CellularPoll(build="verified", session=uuid4()))
    return World(
        database,
        space,
        owner.user_id,
        bot,
        run,
        tool,
        paired.identity,
        connectors,
        values,
        clock,
        queue,
        wire,
        ticks,
        resolver,
        app,
        Phone(cast(str, authentication.issue(paired.identity)["accessToken"])),
        PhoneToolContext(
            space, owner.user_id, owner.user_id, bot, thread, run, uuid4(), "worker-1", 1
        ),
        connection,
    )


async def _cancel_run(world: World) -> None:
    await world.database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", world.run)


async def _finish_cancelling_run(world: World) -> None:
    await world.database.execute("UPDATE runs SET status='cancelled' WHERE id=$1", world.run)


async def _revoke_grant(world: World) -> None:
    await world.database.execute(
        "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2", world.bot, world.grant_tool
    )


async def _withdraw_tool(world: World) -> None:
    await world.database.execute("UPDATE tools SET state='missing' WHERE id=$1", world.grant_tool)


async def _unpair(world: World) -> None:
    assert await world.connectors.remove(world.space, world.user, world.identity.connector_id)


async def _rotate_credential(world: World) -> None:
    await world.database.execute(
        "UPDATE connectors SET credential_stamp=$2 WHERE id=$1",
        world.identity.connector_id,
        uuid4(),
    )


async def _leave_space(world: World) -> None:
    await world.database.execute(
        "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", world.space, world.user
    )


async def _choose_other_bots(world: World) -> None:
    await world.database.execute(
        "UPDATE connectors SET only_chosen_bots=true WHERE id=$1", world.identity.connector_id
    )


async def _disable_phone_calls(world: World) -> None:
    world.policy_values["AllowPhoneCalls"] = "false"


async def _expire_offer(world: World) -> None:
    world.clock.now += timedelta(minutes=11)


_BOT_CAUSES: dict[str, Callable[[World], Awaitable[None]]] = {
    "run cancel requested": _cancel_run,
    "run cancelled": _finish_cancelling_run,
    "phone grant revoked": _revoke_grant,
    "phone tool withdrawn": _withdraw_tool,
    "phone unpaired": _unpair,
    "phone credential replaced": _rotate_credential,
    "person left the space": _leave_space,
    "phone no longer lets this bot use it": _choose_other_bots,
    "operator disabled phone calls": _disable_phone_calls,
    "offer expired": _expire_offer,
}


@pytest.mark.parametrize("cause", sorted(_BOT_CAUSES))
async def test_a_live_bot_call_ends_at_the_next_watch_tick_after_its_authority_ends(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, cause: str
) -> None:
    world = await _world(database, app_pool)
    serving = await world.answered(await world.place())
    assert await world.status() == "in_progress"

    # Two quiet seconds change nothing: the call is still carrying audio afterwards.
    world.ticks.pass_one()
    await world.ticks.until_waiting(2)
    world.wire.events.put_nowait(_audio(b"b" * _FRAME))
    await world.phone.until(lambda: b"b" * _FRAME in world.phone.received)
    assert not serving.done()

    await _BOT_CAUSES[cause](world)
    world.ticks.pass_one()
    async with asyncio.timeout(5):
        await serving

    assert world.phone.sent[-1] == {"type": "websocket.close", "code": 1008, "reason": ""}
    assert world.ticks.intervals == [2.0, 2.0]
    assert world.wire.closed
    assert await world.status() == "failed"
    # Nothing is relayed once the watch has spoken.
    assert world.phone.received == [b"\x02", b"\x04", b"a" * _FRAME, b"b" * _FRAME]


@pytest.mark.parametrize(
    "cause", ["run cancel requested", "phone grant revoked", "phone unpaired", "offer expired"]
)
@pytest.mark.parametrize("path", [_PATH, "/api/connector/cellular/v1/media"], ids=["call", "media"])
async def test_a_call_that_lost_its_authority_while_the_offer_waited_never_dials(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, cause: str, path: str
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    await _BOT_CAUSES[cause](world)
    world.phone.offer(offer)

    async with asyncio.timeout(5):
        await world.phone.serve(world.app, path=path)

    assert world.phone.received == []
    assert world.phone.sent[-1]["type"] == "websocket.close"
    assert world.phone.sent[-1]["code"] == 1008
    assert world.wire.plan is None
    # An unpaired phone is turned away before it can claim; the unclaimed offer lapses in 20 s.
    if cause == "phone unpaired":
        assert await world.status() == "queued"
        world.clock.now += timedelta(seconds=20)
    assert await world.status() == "failed"
    assert await world.queue.pending(world.identity) is None


async def test_a_run_cancelled_while_the_phone_rings_is_never_connected_to_the_live_model(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    world.phone.offer(await world.place())
    serving = world.phone.serve(world.app)
    await world.phone.until(lambda: b"\x02" in world.phone.received)
    # .NET opens a bot call's live voice before dialing and holds its greeting until the answer.
    assert world.wire.plan is not None and world.wire.plan.defer_opening
    assert world.wire.sent == []

    await _cancel_run(world)
    world.phone.say(b"\x03")
    async with asyncio.timeout(5):
        await serving

    assert world.phone.received == [b"\x02"]
    assert world.phone.sent[-1]["code"] == 1008
    # The greeting was never said and the provider connection is closed.
    assert world.wire.sent == [] and world.wire.closed
    assert await world.status() == "failed"


async def test_a_call_no_bot_placed_rests_on_the_phone_credential_alone(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.queue.place(
        world.identity, uuid4(), world.connection, "gemini-live", "Kore", "+14155550123"
    )
    serving = await world.answered(offer)
    assert world.wire.plan is not None and world.wire.plan.tools == ()

    # The run is nothing to this call, so cancelling it changes nothing.
    await _cancel_run(world)
    world.ticks.pass_one()
    await world.ticks.until_waiting(2)
    world.wire.events.put_nowait(_audio(b"b" * _FRAME))
    await world.phone.until(lambda: b"b" * _FRAME in world.phone.received)

    await _unpair(world)
    world.ticks.pass_one()
    async with asyncio.timeout(5):
        await serving
    assert world.phone.sent[-1]["code"] == 1008
    assert world.wire.closed


async def test_one_phone_carries_one_call_and_a_session_without_a_recheck_carries_none(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    assert await world.queue.claim(world.identity, offer) == offer
    assert await world.queue.claim(world.identity, offer) is None
    assert isinstance(await world.queue.standing(offer), CellularStanding)
    await world.queue.finished(offer, failed=False)
    assert await world.queue.standing(offer) is None

    class Unwatched:
        def connect(
            self, identity: ConnectorIdentity, offer: CellularOffer, incoming: AsyncIterator[bytes]
        ) -> AsyncIterator[bytes]:
            raise AssertionError((identity, offer, incoming))

    tickets = Tickets([Fernet.generate_key()])
    authentication = ConnectorAuthentication(app_pool, tickets)
    app = FastAPI()
    app.include_router(cellular_routes(authentication, world.queue, Unwatched(), DEFAULT))
    phone = Phone(cast(str, authentication.issue(world.identity)["accessToken"]))
    async with asyncio.timeout(5):
        await phone.serve(app)
    assert phone.sent == [{"type": "websocket.close", "code": 1013, "reason": ""}]


async def test_the_watch_reads_authority_in_one_statement_of_its_own_transaction(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    assert await world.queue.claim(world.identity, offer) == offer
    session = RealtimeCellularSession(world.resolver, world.wire.open, world.queue)
    statements: list[str] = []

    def record(entry: Any) -> None:
        statements.append(entry.query)

    # Pin the pool to one connection so every statement of the tick is seen.
    held = [await app_pool.raw_pool.acquire() for _ in range(3)]
    try:
        async with app_pool.raw_pool.acquire() as connection:
            connection.add_query_logger(record)
        assert await session.still_allowed(world.identity, offer)
    finally:
        for connection in held:
            await app_pool.raw_pool.release(connection)

    # The tenant transaction holds the scope's own first statement and exactly one read.
    opened = next(index for index, text in enumerate(statements) if text.startswith("BEGIN"))
    closed = next(index for index, text in enumerate(statements) if text.startswith("ROLLBACK"))
    inside = statements[opened + 1 : closed]
    assert len(inside) == 2 and "set_config('drover.space_id'" in inside[0]
    assert inside[1] == realtime._CELLULAR_AUTHORITY
    assert sum(text == realtime._CELLULAR_AUTHORITY for text in statements) == 1


async def test_a_bot_placed_call_carries_its_task_and_the_only_tool_it_may_use(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    request = PhoneCallRequest("+14155550123", " Ask for the hours. ", None, 2, "We met in May.")

    plan = await world.resolver.cellular(world.identity, offer, request, False)
    assert "answer pending questions before closing" in plan.instructions
    assert plan.tools == (_END_TOOL,)
    assert plan.opening == "Hi, I\u2019m an AI assistant. Is now a good time?"
    assert "The owner approved this call task:\nAsk for the hours.\n" in plan.instructions
    assert "and immediately invoke end_call. You are authorized to hang up." in plan.instructions
    assert plan.instructions.endswith("The only permitted tool is end_call for this call.")
    assert "begin with this approved sentence: We met in May.\n" in plan.instructions

    agreed = await world.resolver.cellular(world.identity, offer, request, True)
    assert agreed.opening == "Hi, I\u2019m an AI assistant. We met in May."
    assert "approved sentence" not in agreed.instructions

    plain = await world.resolver.cellular(world.identity, offer)
    assert plain.tools == () and not plain.defer_opening
    assert plain.opening == (
        "Hello, I am an AI voice calling on someone's behalf. Is it okay to continue?"
    )


# The session alone, as the .NET CellularMediaTests drive CellularMedia.Run.


class _Plans:
    def __init__(self, plan: RealtimePlan) -> None:
        self.plan = plan

    async def cellular_allowed(
        self, identity: ConnectorIdentity, offer: CellularOffer, context: PhoneToolContext | None
    ) -> bool:
        del identity, offer, context
        return True

    async def cellular(
        self,
        identity: ConnectorIdentity,
        offer: CellularOffer,
        request: PhoneCallRequest | None = None,
        prior_consent: bool = False,
        announce_as_ai: bool = True,
    ) -> RealtimePlan:
        del identity, offer, request, prior_consent, announce_as_ai
        return self.plan


class _Calls:
    def __init__(self, request: PhoneCallRequest | None) -> None:
        self.request = request
        self.failed: bool | None = None
        self.reason: str | None = None

    async def connected(self, offer: CellularOffer) -> None:
        del offer

    async def append_turn(self, offer: CellularOffer, speaker: str, text: str) -> None:
        del offer, speaker, text

    async def take_guidance(self, offer: CellularOffer) -> str | None:
        del offer
        return None

    async def standing(self, offer: CellularOffer) -> CellularStanding | None:
        del offer
        return CellularStanding(request=self.request)

    async def finished(self, offer: CellularOffer, *, failed: bool, reason: str) -> None:
        del offer
        if self.failed is None:
            self.failed = failed
            self.reason = reason


def _plan(*tools: RealtimeTool) -> RealtimePlan:
    return RealtimePlan(
        ProviderConfig("openai", "gpt-realtime", api_key="test"),
        "gpt-realtime",
        "alloy",
        "instructions",
        max_minutes=1,
        max_seconds=60,
        tools=tools,
    )


def _offer() -> tuple[ConnectorIdentity, CellularOffer]:
    offer = CellularOffer(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        "gpt-realtime",
        "alloy",
        "+14155550123",
        "build",
        "2099-01-01T00:00:00+00:00",
    )
    return ConnectorIdentity(offer.space_id, uuid4(), offer.connector_id, uuid4()), offer


_BOT_REQUEST = PhoneCallRequest("+14155550123", "Ask for the hours.", None, 2, None)


async def _handset(closed: asyncio.Event) -> AsyncIterator[bytes]:
    yield b"\x03"
    await closed.wait()


async def test_a_goodbye_drains_before_disconnect_and_waits_for_the_phone() -> None:
    wire, calls, closed = Wire(), _Calls(_BOT_REQUEST), asyncio.Event()
    wire.events.put_nowait(_audio(bytes([12, 34])))
    wire.events.put_nowait(_tool("end_call", "{ }"))
    session = RealtimeCellularSession(
        cast(RealtimeResolver, _Plans(_plan(_END_TOOL))), wire.open, calls
    )
    outputs = session.connect(*_offer(), _handset(closed))

    assert [await anext(outputs), await anext(outputs)] == [b"\x02", b"\x04"]
    farewell = await anext(outputs)
    assert len(farewell) == _FRAME and farewell[:3] == bytes([12, 34, 0])
    assert await anext(outputs) == b"\x06"

    # Only the handset can confirm that the carrier call ended.
    waiting = asyncio.ensure_future(anext(outputs, None))
    await asyncio.sleep(0)
    assert not waiting.done() and calls.failed is None
    closed.set()
    assert await waiting is None
    assert calls.failed is False and wire.closed


@pytest.mark.parametrize(
    ("bot_placed", "name", "arguments"),
    [
        (False, "end_call", "{}"),
        (True, "other_tool", "{}"),
        (True, "end_call", "null"),
        (True, "end_call", "{"),
        (True, "end_call", '{"destination":"another call"}'),
    ],
)
async def test_only_an_empty_disconnect_request_for_the_current_bot_call_is_accepted(
    bot_placed: bool, name: str, arguments: str
) -> None:
    wire, calls = Wire(), _Calls(_BOT_REQUEST if bot_placed else None)
    wire.events.put_nowait(_tool(name, arguments))
    session = RealtimeCellularSession(
        cast(RealtimeResolver, _Plans(_plan(_END_TOOL))), wire.open, calls
    )

    outputs = [item async for item in session.connect(*_offer(), _handset(asyncio.Event()))]

    assert outputs == [b"\x02", b"\x04"]
    assert calls.failed is True and wire.closed


async def test_a_phone_that_never_confirms_the_disconnect_fails_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(realtime, "_DISCONNECT_WAIT_SECONDS", 0.01)
    wire, calls = Wire(), _Calls(_BOT_REQUEST)
    wire.events.put_nowait(_tool("end_call", "{}"))
    session = RealtimeCellularSession(
        cast(RealtimeResolver, _Plans(_plan(_END_TOOL))), wire.open, calls
    )

    outputs = [item async for item in session.connect(*_offer(), _handset(asyncio.Event()))]

    assert outputs == [b"\x02", b"\x04", b"\x06"]
    assert calls.failed is True and wire.closed


async def test_a_refused_call_raises_before_the_dial_byte_and_is_recorded_as_failed() -> None:
    class Revoked(_Plans):
        async def cellular_allowed(
            self,
            identity: ConnectorIdentity,
            offer: CellularOffer,
            context: PhoneToolContext | None,
        ) -> bool:
            del identity, offer, context
            return False

    wire, calls = Wire(), _Calls(_BOT_REQUEST)
    session = RealtimeCellularSession(cast(RealtimeResolver, Revoked(_plan())), wire.open, calls)

    with pytest.raises(CellularRefused):
        await anext(session.connect(*_offer(), _handset(asyncio.Event())))
    assert calls.failed is True and wire.plan is None


async def test_a_live_call_never_surfaces_a_tool_request() -> None:
    live = Wire()
    live.events.put_nowait(_tool("end_call", "{}"))
    live.events.put_nowait(None)

    async def quiet() -> AsyncIterator[LiveCallInput]:
        await asyncio.Event().wait()
        yield b""

    provider = RealtimeCallProvider(cast(RealtimeResolver, _LivePlans(_plan())), live.open)
    frames = [item async for item in provider.connect(uuid4(), uuid4(), uuid4(), quiet())]
    assert [cast(dict[str, object], frame)["type"] for frame in frames] == ["ready", "ended"]


class _LivePlans:
    def __init__(self, plan: RealtimePlan) -> None:
        self.plan = plan

    async def call(self, space: UUID, user: UUID, thread: UUID) -> RealtimePlan:
        del space, user, thread
        return self.plan


class _Socket:
    def __init__(self, *replies: object) -> None:
        self.sent: list[Any] = []
        self._replies = list(replies)

    async def send_json(self, value: object, dumps: Callable[[object], str]) -> None:
        self.sent.append(json.loads(dumps(value)))

    async def receive(self) -> SimpleNamespace:
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(self._replies.pop(0)))


async def test_both_live_wires_declare_the_hang_up_tool_say_the_opening_and_report_its_request() -> (
    None
):
    tools = _plan(_END_TOOL)
    plan = RealtimePlan(
        tools.config,
        tools.model,
        tools.voice,
        tools.instructions,
        tools=tools.tools,
        opening="Hi, I\u2019m an AI assistant. Is now a good time?",
    )
    asked = "Say exactly this once, then listen: Hi, I\u2019m an AI assistant. Is now a good time?"
    openai = _Socket()
    await OpenAIRealtimeWire(cast(Any, None), cast(Any, openai))._configure(plan)
    session = openai.sent[0]["session"]
    assert session["tool_choice"] == "auto"
    assert session["tools"] == [
        {
            "type": "function",
            "name": "end_call",
            "description": _END_TOOL.description,
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }
    ]
    assert openai.sent[1:] == [
        {
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": asked}],
            },
        },
        {"type": "response.create"},
    ]
    plain = _Socket()
    await OpenAIRealtimeWire(cast(Any, None), cast(Any, plain))._configure(_plan())
    assert "tools" not in plain.sent[0]["session"] and "tool_choice" not in plain.sent[0]["session"]

    gemini = _Socket({"setupComplete": {}})
    wire = GeminiRealtimeWire(cast(Any, None), cast(Any, gemini))
    await wire._configure(plan)
    assert gemini.sent[0]["setup"]["tools"] == [
        {
            "functionDeclarations": [
                {
                    "name": "end_call",
                    "description": _END_TOOL.description,
                    "parametersJsonSchema": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                }
            ]
        }
    ]
    assert gemini.sent[1:] == [{"realtimeInput": {"text": asked}}]
    assert wire._translate_native(
        {"toolCall": {"functionCalls": [{"id": "finish", "name": "end_call", "args": {}}]}}
    ) == (
        {
            "type": "response.function_call_arguments.done",
            "call_id": "finish",
            "name": "end_call",
            "arguments": "{}",
        },
    )
    with pytest.raises(ValueError, match="malformed"):
        wire._translate_native({"toolCall": {"functionCalls": [{"id": "", "name": "end_call"}]}})


async def test_the_call_limit_counts_from_the_accepted_socket_and_ends_the_call_as_failed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # CellularEndpoint: ending.CancelAfter(min(limit, what is left of the offer)) right after the
    # socket is accepted, before the offer is even read; the cancelled call is recorded failed.
    world = await _world(database, app_pool)
    offer = await world.place()
    # An unclaimed offer lapses in 20 s, so a short limit is set here rather than waited for.
    monkeypatch.setattr(world.queue, "call_seconds", lambda _: 0.8)
    loop = asyncio.get_running_loop()
    serving = world.phone.serve(world.app)
    accepted = loop.time()
    # The phone takes its time to name the offer: that wait counts against the call too.
    await asyncio.sleep(0.3)
    world.phone.offer(offer)
    await world.phone.until(lambda: b"\x02" in world.phone.received)
    world.phone.say(b"\x03")
    await world.phone.until(lambda: b"\x04" in world.phone.received)
    world.wire.events.put_nowait(_audio(b"a" * _FRAME))
    await world.phone.until(lambda: b"a" * _FRAME in world.phone.received)

    async with asyncio.timeout(5):
        await serving
    ended = loop.time() - accepted

    details = await world.queue.tool_read(world.context, f"sim-{world.context.tool_call.hex}")
    assert details.connected_at and details.end_reason == "time_limit"
    assert 0.8 <= ended < 1.3
    assert world.phone.sent[-1] == {"type": "websocket.close", "code": 1008, "reason": ""}
    assert world.wire.closed
    assert await world.status() == "failed"


@pytest.mark.parametrize(
    ("phone", "call", "left", "seconds"),
    [
        ("5", "10", 600, 300.0),
        ("10", "3", 600, 180.0),
        ("5", "NoLimit", 90, 90.0),
        ("5", "5", 0, 0.0),
    ],
)
def test_a_call_lasts_the_shorter_of_the_phone_and_call_limits_and_what_is_left_of_its_offer(
    phone: str, call: str, left: int, seconds: float
) -> None:
    clock = Clock()
    values = {**DEFAULT.values, "MaxPhoneCallMinutes": phone, "MaxCallMinutes": call}
    queue = CellularQueue(Policy(DEFAULT.preset, values, DEFAULT.terms), clock)
    offer = SimpleNamespace(expires_at=(clock.now + timedelta(seconds=left)).isoformat())

    assert queue.call_seconds(cast("CellularOffer", offer)) == seconds


async def test_unclaimed_call_expires_even_if_phone_readiness_lapsed_first(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    world.clock.now += timedelta(seconds=25)
    offer = await world.place()
    world.clock.now += timedelta(seconds=21)
    details = await world.queue.tool_read(world.context, f"sim-{offer.request_id.hex}")
    assert details.status == "failed" and details.end_reason == "unclaimed"
    assert details.connected_at is None and not details.transcript
    assert await world.queue.claim(world.identity, offer) is None
