"""A live call whose model only holds the conversation (VoiceCallWorkTests).

What it hands over becomes the person's message, the bot answers it in an ordinary run claimed by
the worker, and the run's reply is told to the voice to say. Real PostgreSQL, the real call route.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope
from stored_replies import stores_replies
from test_files_postgres import _client, _seed

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.agents import ToolCallRequest
from drover.agents.events import AgentEvent, RunFinished, TextDelta
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT
from drover.vault import Vault
from drover.voice import calls
from drover.voice.call_work import (
    CARD_SHOWN,
    HANDOVER_CALL_GUIDANCE,
    HANDOVER_TOOL,
    NO_REPLY,
    NOTHING_ASKED,
    PROGRESS_AFTER,
    PROGRESS_EVERY,
    STILL_WORKING,
    WORK_STARTED,
    CallWork,
)
from drover.voice.live_wire import WORK_HANDED_OVER
from drover.voice.realtime import (
    SPOKEN_REPLY_INSTRUCTION,
    RealtimeCallProvider,
    RealtimePlan,
    RealtimeResolver,
)
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.tools import Governor

PATIENCE = 10.0


@dataclass
class Clock:
    now: float = 1_000.0

    def __call__(self) -> float:
        return self.now


class HandingWire:
    """Stands in for a live model that holds the conversation and hands the substance over."""

    def __init__(self, plan: RealtimePlan) -> None:
        self.plan = plan
        self.events: asyncio.Queue[Mapping[str, object] | None] = asyncio.Queue()
        self.reports: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self.sent: list[Mapping[str, object]] = []
        self.sent_changed = asyncio.Event()

    def does(self, *said: tuple[str, str]) -> None:
        for kind, text in said:
            if kind == "person":
                self.events.put_nowait(
                    {
                        "type": "conversation.item.input_audio_transcription.completed",
                        "transcript": text,
                    }
                )
            elif kind == "bot":
                self.events.put_nowait(
                    {"type": "response.output_audio_transcript.delta", "delta": text}
                )
                self.events.put_nowait({"type": "response.done"})
            else:
                self.events.put_nowait({"type": WORK_HANDED_OVER, "id": text})

    async def next_report(self) -> tuple[str, str]:
        return await asyncio.wait_for(self.reports.get(), PATIENCE)

    async def send(self, value: Mapping[str, object]) -> None:
        self.sent.append(value)
        self.sent_changed.set()

    async def wait_sent(
        self, matches: Callable[[Mapping[str, object]], bool]
    ) -> Mapping[str, object]:
        async with asyncio.timeout(PATIENCE):
            while True:
                found = next((value for value in self.sent if matches(value)), None)
                if found is not None:
                    return found
                await self.sent_changed.wait()
                self.sent_changed.clear()

    async def receive(self) -> Mapping[str, object] | None:
        return await self.events.get()

    async def report(self, work_id: str, text: str) -> None:
        self.reports.put_nowait((work_id, text))

    async def close(self) -> None:
        pass


def _tool_output(frame: Mapping[str, object], call_id: str) -> dict[str, object] | None:
    item = frame.get("item")
    if isinstance(item, dict):
        record = cast(dict[str, object], item)
        if record.get("type") == "function_call_output" and record.get("call_id") == call_id:
            return record
    return None


class _Resolver(RealtimeResolver):
    def __init__(self, pool: DatabasePool, vault: Vault, clock: Clock) -> None:
        super().__init__(pool, vault, DEFAULT)
        self.clock = clock

    def call_work(self) -> CallWork:
        # Heartbeats come quickly so the test's clock, not the wall's, decides what is due.
        return CallWork(self._pool, self._policy, clock=self.clock, heartbeat_seconds=0.02)


type Script = Callable[[Claim], AsyncIterator[AgentEvent]]


@dataclass
class _Call:
    database: asyncpg.Connection
    pool: DatabasePool
    space: UUID
    owner: UUID
    bot: UUID
    thread: UUID
    clock: Clock
    wire: HandingWire
    frames: asyncio.Queue[Message]
    inputs: asyncio.Queue[Message]
    resolver: RealtimeResolver
    runs: list[asyncio.Task[bool]] = field(default_factory=list)

    async def text_frame(self) -> dict[str, object]:
        while True:
            sent = await asyncio.wait_for(self.frames.get(), PATIENCE)
            if sent["type"] == "websocket.send" and sent.get("text"):
                value: dict[str, object] = json.loads(sent["text"])
                return value

    def run_next(self, script: Script) -> None:
        """The worker claims the run the call queued, as it would any other run."""

        async def claim() -> bool:
            async with asyncio.timeout(PATIENCE):
                while True:
                    if await Runner(self.pool, stores_replies(script)).run_one():
                        return True
                    await asyncio.sleep(0.02)

        self.runs.append(asyncio.create_task(claim()))

    async def hang_up(self) -> list[Message]:
        self.inputs.put_nowait({"type": "websocket.disconnect", "code": 1000})
        sent: list[Message] = []
        while True:
            message = await asyncio.wait_for(self.frames.get(), PATIENCE)
            sent.append(message)
            if message["type"] == "websocket.close":
                return sent

    async def messages(self) -> list[tuple[str, str, bool]]:
        rows = await self.database.fetch(
            """SELECT role,parts->0->>'text' AS text,run_id IS NOT NULL AS in_run FROM messages
                WHERE thread_id=$1 ORDER BY position""",
            self.thread,
        )
        return [(row["role"], row["text"], row["in_run"]) for row in rows]


@asynccontextmanager
async def _call(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    *,
    tools: tuple[str, ...] = (),
    live: str = "gpt-live-1.1",
    before: Callable[[UUID, UUID, UUID], Awaitable[None]] | None = None,
) -> AsyncIterator[_Call]:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = UUID(
            (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
        )
    vault = Vault([secrets.token_bytes(32)])
    connection = await database.fetchval("SELECT model_connection_id FROM bots WHERE id=$1", bot)
    await database.execute(
        """UPDATE model_connections
              SET kind='openai_compatible',base_url='https://voice.example.test/v1',status='ready'
            WHERE id=$1""",
        connection,
    )
    if live.startswith("gemini"):
        connection = uuid4()
        async with TenantScope(
            app_pool.raw_pool, TenantContext(space, owner.user_id)
        ).begin() as work:
            key = await vault.store(
                work, space, owner.user_id, "model_key", secrets.token_urlsafe(24)
            )
            await work.commit()
        await database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,
                                             status,secret_id)
               VALUES($1,$2,'Gemini','gemini','api_key','space','ready',$3)""",
            connection,
            space,
            key,
        )
    # A gpt-live model hands its work over; the bot's own model answers it in runs.
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
                                      capabilities,operator_capabilities,last_seen_at)
           VALUES($1,$2,$3,'Live','available','{}','{"realtime_voice":true}',now())""",
        space,
        connection,
        live,
    )
    await database.execute(
        "UPDATE bots SET voice=$2,instructions='Answer briefly.' WHERE id=$1",
        bot,
        json.dumps({"live": {"connectionId": str(connection), "model": live, "voice": "Puck"}}),
    )
    if tools:
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               SELECT space_id,$1,id,'allow','current' FROM tools
                WHERE space_id=$2 AND name = ANY($3::text[])""",
            bot,
            space,
            list(tools),
        )
    if before is not None:
        await before(space, owner.user_id, thread)
    clock = Clock()
    opened: asyncio.Queue[HandingWire] = asyncio.Queue()

    async def open_wire(plan: RealtimePlan) -> HandingWire:
        wire = HandingWire(plan)
        opened.put_nowait(wire)
        return wire

    resolver = _Resolver(app_pool, vault, clock)
    realtime = RealtimeCallProvider(resolver, open_wire)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        calls.call_routes(Authentication(Accounts(app_pool), tickets), app_pool, realtime)
    )
    token = tickets.issue("session", owner)
    frames: asyncio.Queue[Message] = asyncio.Queue()
    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    path = f"/api/spaces/{space}/threads/{thread}/call"
    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "scheme": "wss",
        "headers": [
            (b"host", b"app.example.test"),
            (b"cookie", f"__Host-Drover.Session={token}".encode()),
            (b"origin", b"https://app.example.test:443"),
        ],
        "subprotocols": [],
    }

    async def send(message: Message) -> None:
        frames.put_nowait(message)

    served = asyncio.create_task(app(scope, inputs.get, send))
    wire = await asyncio.wait_for(opened.get(), PATIENCE)
    call = _Call(
        database, app_pool, space, owner.user_id, bot, thread, clock, wire, frames, inputs, resolver
    )
    try:
        assert (await call.text_frame())["type"] == "ready"
        yield call
    finally:
        inputs.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(served, PATIENCE)
        for run in call.runs:
            await asyncio.wait_for(run, PATIENCE)


def _answers(*events: AgentEvent) -> Script:
    async def script(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        for event in events:
            yield event

    return script


async def test_handed_over_work_is_the_persons_message_and_the_bots_run_and_its_reply_is_told(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async def earlier(space: UUID, user: UUID, thread: UUID) -> None:
        bot = await database.fetchval("SELECT bot_id FROM threads WHERE id=$1", thread)
        await database.execute(
            "UPDATE bots SET name='Inbox Desk',description_for_bots='Helps triage the inbox.' WHERE id=$1",
            bot,
        )
        for position, (role, text) in enumerate(
            (("user", "Check my inbox."), ("assistant", "Your inbox is open.")), 1
        ):
            await database.execute(
                """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,author_user_id,
                                        author_bot_id,parts,position,created_at)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,now())""",
                uuid4(),
                space,
                user,
                thread,
                role,
                user if role == "user" else None,
                bot if role == "assistant" else None,
                json.dumps([{"type": "text", "text": text}]),
                position,
            )

    async with _call(database, app_pool, before=earlier) as call:
        call.wire.does(
            ("person", "Hello."),
            ("bot", "Hi there."),
            ("person", "What is waiting for me?"),
            ("work", "work_1"),
            ("bot", "One moment."),
        )
        call.run_next(
            _answers(TextDelta("Two things are **waiting**.", None), RunFinished("completed"))
        )
        report = await call.wire.next_report()
        call.wire.does(
            ("bot", "You have two things waiting."), ("person", "Thanks."), ("bot", "Any time.")
        )
        while await call.text_frame() != {"type": "bot_said", "text": "Any time."}:
            pass
        # The last exchange is written as the call ends.
        frames = await call.hang_up()
        instructions = call.wire.plan.instructions
        history = call.wire.plan.history
        messages = await call.messages()

    assert instructions.startswith("You are Inbox Desk, the bot this person called.")
    assert "Use Inbox Desk when asked who you are." in instructions
    assert "Helps triage the inbox." in instructions
    assert instructions.endswith(SPOKEN_REPLY_INSTRUCTION)
    # The bot's instructions stay with its runs.
    assert "Answer briefly." not in instructions
    assert call.wire.plan.hands_over and call.wire.plan.tools == ()
    assert history == (("user", "Check my inbox."), ("assistant", "Your inbox is open."))
    # The reply is made plain for speech.
    assert report == ("work_1", "Two things are waiting.")
    assert frames[-1]["type"] == "websocket.close"
    assert messages == [
        ("user", "Check my inbox.", False),
        ("assistant", "Your inbox is open.", False),
        ("user", "Hello.", False),
        ("assistant", "Hi there.", False),
        ("user", "What is waiting for me?", False),
        ("assistant", "Two things are **waiting**.", True),
        ("user", "Thanks.", False),
        ("assistant", "Any time.", False),
    ]


async def test_work_handed_over_with_nothing_asked_starts_no_run_and_says_so(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _call(database, app_pool) as call:
        call.wire.does(("work", "work_1"))
        report = await call.wire.next_report()
        await call.hang_up()
        messages = await call.messages()
        runs = await database.fetchval("SELECT count(*) FROM runs WHERE thread_id=$1", call.thread)

    assert report == ("work_1", NOTHING_ASKED)
    assert messages == []
    assert runs == 0


async def test_small_talk_while_the_bot_works_is_said_and_not_kept_and_the_call_goes_on(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _call(database, app_pool) as call:
        # The bot is at work on something sent before the call.
        await database.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
                                depth,status,tainted,attempt,last_event_seq)
               SELECT $1,space_id,id,bot_id,audience_user_id,'message',$1,0,'running',false,0,0
                 FROM threads WHERE id=$2""",
            uuid4(),
            call.thread,
        )
        call.wire.does(
            ("person", "Still there?"), ("bot", "Yes, still working."), ("person", "Good.")
        )
        said = [await call.text_frame() for _ in range(4)]
        frames = await call.hang_up()
        messages = await call.messages()

    assert [
        (frame["type"], frame.get("text")) for frame in said if frame["type"] != "bot_saying"
    ] == [
        ("person_said", "Still there?"),
        ("bot_said", "Yes, still working."),
        ("person_said", "Good."),
    ]
    assert not any('"failed"' in str(frame.get("text")) for frame in frames)
    assert frames[-1]["type"] == "websocket.close"
    # The run is the conversation's one writer.
    assert messages == []


async def test_handed_over_work_that_shows_a_card_reports_the_card_instead_of_no_reply(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    offered: list[str] = []

    async def shows_a_card(claim: Claim) -> AsyncIterator[AgentEvent]:
        governor = Governor(app_pool, claim)
        tools = {tool.name: tool for tool in (await governor.prepare())[0]}
        offered.extend(tools)
        shown = await governor.invoke(
            ToolCallRequest(
                str(claim.run),
                "call_msft_1",
                tools["conversation_show"].tool_id,
                "conversation_show",
                {
                    "kind": "board",
                    "title": "MSFT snapshot",
                    "figures": [{"label": "Price", "value": "$420.50"}],
                    "states": [],
                    "rows": [],
                },
                False,
            )
        )
        assert not shown.is_error, shown.result
        yield RunFinished("completed")

    async with _call(database, app_pool, tools=("conversation.show",)) as call:
        call.wire.does(
            ("person", "Show MSFT stock as a widget."),
            ("work", "work_card_1"),
            ("bot", "One moment."),
        )
        call.run_next(shows_a_card)
        work, text = await call.wire.next_report()
        await call.hang_up()

    assert work == "work_card_1"
    assert text != NO_REPLY
    assert "MSFT snapshot" in text and "420.50" in text and CARD_SHOWN in text
    assert "conversation_show" in offered


@dataclass
class _Paused:
    started: asyncio.Event = field(default_factory=asyncio.Event)
    go_on: asyncio.Event = field(default_factory=asyncio.Event)

    def script(self, before: Callable[[Claim], Awaitable[None]] | None = None) -> Script:
        async def pauses(claim: Claim) -> AsyncIterator[AgentEvent]:
            if before is not None:
                await before(claim)
            self.started.set()
            await self.go_on.wait()
            yield TextDelta("Done.", None)
            yield RunFinished("completed")

        return pauses


async def test_work_that_takes_a_while_tells_the_voice_it_goes_on_and_not_more_often_than_it_can_use(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    paused = _Paused()
    async with _call(database, app_pool) as call:
        call.wire.does(
            ("person", "Go through last month's numbers."),
            ("work", "work_long_1"),
            ("bot", "Hmm, let me look."),
        )
        call.run_next(paused.script())
        await asyncio.wait_for(paused.started.wait(), PATIENCE)
        await asyncio.sleep(0.2)
        early = call.wire.reports.qsize()
        # The call's own run does not end the call's authority while it works.
        authorization = call.wire.plan.authorization
        assert authorization is not None
        await call.resolver.revalidate(authorization)
        call.clock.now += PROGRESS_AFTER
        first = await call.wire.next_report()
        # Several heartbeats pass with the clock still: the next note is not due.
        await asyncio.sleep(0.3)
        soon_after = call.wire.reports.qsize()
        call.clock.now += PROGRESS_EVERY
        second = await call.wire.next_report()
        paused.go_on.set()
        assert await call.wire.next_report() == ("work_long_1", "Done.")
        await call.hang_up()

    # Work that has only begun is not worth a word.
    assert early == 0
    assert first == ("work_long_1", STILL_WORKING)
    assert soon_after == 0
    assert second == ("work_long_1", STILL_WORKING)


async def test_a_note_that_work_goes_on_names_what_the_bot_is_doing(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    paused = _Paused()

    async def asks_the_time(claim: Claim) -> None:
        governor = Governor(app_pool, claim)
        tools = {tool.name: tool for tool in (await governor.prepare())[0]}
        await governor.invoke(
            ToolCallRequest(
                str(claim.run), "call_time_1", tools["time_now"].tool_id, "time_now", {}, False
            )
        )

    async with _call(database, app_pool, tools=("time.now",)) as call:
        call.wire.does(
            ("person", "What time is it in Lisbon?"),
            ("work", "work_tool_1"),
            ("bot", "Okay, one moment."),
        )
        call.run_next(paused.script(asks_the_time))
        await asyncio.wait_for(paused.started.wait(), PATIENCE)
        call.clock.now += PROGRESS_AFTER
        work, note = await call.wire.next_report()
        paused.go_on.set()
        await call.wire.next_report()
        await call.hang_up()

    assert work == "work_tool_1"
    assert note.startswith(f"{STILL_WORKING} Now: ") and note.endswith(".")
    assert "\n" not in note


async def test_discovery_marks_speech_models_by_name_and_keeps_what_the_catalog_knew(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    provider = web.Application()
    names = ["gpt-live-1.1", "gpt-live-transcribe", "kokoro-82m", "local-chat"]

    async def models(request: web.Request) -> web.Response:
        del request
        return web.json_response({"data": [{"id": name} for name in names]})

    provider.router.add_get("/v1/models", models)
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
        created = await client.post(
            prefix + "/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Loopback",
                "baseUrl": str(remote.make_url("/v1")),
                "apiKey": secrets.token_urlsafe(32),
            },
        )
        connection = created.json()["id"]
        refresh = f"{prefix}/model-connections/{connection}/models/refresh"
        assert (await client.post(refresh)).status_code == 200
        await database.execute(
            """UPDATE model_catalog SET capabilities=capabilities||'{"context_tokens":8000}'
                WHERE model='gpt-live-1.1'"""
        )
        listed = (await client.post(refresh)).json()["models"]

    found = {entry["model"]: entry["capabilities"] for entry in listed}
    live = found["gpt-live-1.1"]
    assert live["realtimeVoice"] and not live["speechToText"] and not live["toolCalling"]
    # A second look keeps what the catalog already knew about the model.
    assert live["contextSize"] == 8000
    # It writes speech down and holds no call.
    transcribe = found["gpt-live-transcribe"]
    assert transcribe["speechToText"] and not transcribe["realtimeVoice"]
    assert found["kokoro-82m"]["textToSpeech"] and not found["kokoro-82m"]["toolCalling"]
    chat = found["local-chat"]
    assert chat["toolCalling"] and not chat["realtimeVoice"] and not chat["speechToText"]


@pytest.mark.parametrize("live", ["gpt-realtime", "grok-voice", "gemini-live"])
async def test_any_live_model_hands_work_to_the_bot_through_the_tool(
    database: asyncpg.Connection, app_pool: DatabasePool, live: str
) -> None:
    async with _call(database, app_pool, live=live) as call:
        plan = call.wire.plan
        assert plan.hands_over and plan.handover_tool == HANDOVER_TOOL
        assert [tool.name for tool in plan.tools] == [HANDOVER_TOOL]
        assert HANDOVER_CALL_GUIDANCE in plan.instructions
        assert "Answer briefly." not in plan.instructions
        call.wire.does(("person", "What time is it?"))
        call.wire.events.put_nowait(
            {
                "type": "response.function_call_arguments.done",
                "call_id": "call_1",
                "name": HANDOVER_TOOL,
                "arguments": json.dumps({"request": "What time is it?"}),
            }
        )
        ack = await call.wire.wait_sent(lambda frame: _tool_output(frame, "call_1") is not None)
        item = _tool_output(ack, "call_1")
        assert item is not None
        assert json.loads(str(item["output"])) == {
            "status": "started",
            "message": WORK_STARTED,
        }
        assert call.wire.sent[-1] == {"type": "response.create"}
        call.run_next(_answers(TextDelta("It is noon.", None), RunFinished("completed")))
        report = await call.wire.next_report()
        await call.hang_up()
        messages = await call.messages()

    assert report == ("call_1", "It is noon.")
    assert messages == [
        ("user", "What time is it?", False),
        ("assistant", "It is noon.", True),
    ]


async def test_handover_tool_uses_the_request_argument_and_ignores_its_late_transcript(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _call(database, app_pool, live="gpt-realtime") as call:
        call.wire.events.put_nowait(
            {
                "type": "response.function_call_arguments.done",
                "call_id": "call_2",
                "name": HANDOVER_TOOL,
                "arguments": json.dumps({"request": "Check the mail."}),
            }
        )
        call.run_next(_answers(TextDelta("Three messages.", None), RunFinished("completed")))
        report = await call.wire.next_report()
        call.wire.does(("person", "Check the mail."), ("bot", "Three messages, no more."))
        while await call.text_frame() != {"type": "bot_said", "text": "Three messages, no more."}:
            pass
        await call.hang_up()
        messages = await call.messages()

    assert report == ("call_2", "Three messages.")
    assert messages == [
        ("user", "Check the mail.", False),
        ("assistant", "Three messages.", True),
    ]


async def test_direct_live_call_does_not_stream_progress_notes_into_the_conversation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    paused = _Paused()
    async with _call(database, app_pool, live="gemini-live") as call:
        call.wire.does(("person", "Go through last month's numbers."))
        call.wire.events.put_nowait(
            {
                "type": "response.function_call_arguments.done",
                "call_id": "call_3",
                "name": HANDOVER_TOOL,
                "arguments": json.dumps({"request": "Go through last month's numbers."}),
            }
        )
        call.run_next(paused.script())
        await asyncio.wait_for(paused.started.wait(), PATIENCE)
        call.clock.now += PROGRESS_AFTER
        await asyncio.sleep(0.2)
        assert call.wire.reports.qsize() == 0
        paused.go_on.set()
        assert await call.wire.next_report() == ("call_3", "Done.")
        await call.hang_up()
