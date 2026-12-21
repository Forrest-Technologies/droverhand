"""Real ASGI handshake, scoped transcript writes and mid-call revocation."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Mapping
from uuid import UUID

import asyncpg
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope
from test_files_postgres import _client, _seed
from test_voice_postgres import SyntheticRealtime

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.vault import Vault
from drover.voice import calls
from drover.voice.protocols import LiveCallInput, LiveCallOutput
from drover.voice.realtime import (
    RealtimeCallProvider,
    RealtimePlan,
    RealtimeResolver,
    RealtimeUnavailable,
)


class Live(SyntheticRealtime):
    def __init__(self) -> None:
        super().__init__()
        self.closed = asyncio.Event()

    async def connect(
        self, space_id: UUID, user_id: UUID, thread_id: UUID, incoming: AsyncIterator[LiveCallInput]
    ) -> AsyncIterator[LiveCallOutput]:
        try:
            yield {"type": "ready", "model": "synthetic"}
            assert await anext(incoming) == b"sample"
            yield {"type": "person_said", "text": "question"}
            yield {"type": "bot_said", "text": "answer"}
            await asyncio.Event().wait()
        finally:
            self.closed.set()


class GuardWire:
    def __init__(self) -> None:
        self._events: asyncio.Queue[Mapping[str, object] | None] = asyncio.Queue()
        self._events.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "private question",
            }
        )
        self._events.put_nowait(
            {"type": "response.output_audio_transcript.delta", "delta": "private answer"}
        )
        self._events.put_nowait({"type": "response.done"})
        self.closed = False

    async def send(self, value: Mapping[str, object]) -> None:
        del value

    async def receive(self) -> Mapping[str, object] | None:
        return await self._events.get()

    async def close(self) -> None:
        self.closed = True


async def test_call_rechecks_the_cookie_session_and_cancels_provider(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
    live = Live()
    accounts = Accounts(app_pool)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(calls.call_routes(Authentication(accounts, tickets), app_pool, live))
    path = f"/api/spaces/{space}/threads/{thread}/call"
    token = tickets.issue("session", owner)
    cookie = "__Host-Drover.Session=" + token
    async with await _client(app, tickets, owner) as client:
        blocked = await client.get(path, headers={"origin": "https://other.test"})
        assert blocked.status_code == 403
        ready = await client.get(path)
        assert (
            ready.status_code == 426 and ready.json()["title"] == "Open a live call as a WebSocket."
        )
    monkeypatch.setattr(calls, "_CHECK_SECONDS", 0.1)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)
        if "bot_said" in message.get("text", ""):
            await accounts.end(owner)

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    inputs.put_nowait({"type": "websocket.receive", "bytes": b"sample"})
    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "scheme": "wss",
        "headers": [
            (b"host", b"app.example.test"),
            (b"cookie", cookie.encode()),
            (b"origin", b"https://app.example.test:443"),
        ],
        "subprotocols": [],
    }
    async with asyncio.timeout(5):
        await app(scope, inputs.get, send)
    assert sent[0]["type"] == "websocket.accept"
    assert sent[-1]["type"] == "websocket.close" and sent[-1]["code"] == 1008
    assert live.closed.is_set()
    assert (
        await database.fetchval("SELECT count(*) FROM messages WHERE thread_id=$1", UUID(thread))
        == 2
    )


async def test_realtime_guard_rechecks_original_connection_model_credential_and_conversation(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = UUID(
            (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
        )
    connection = await database.fetchval("SELECT model_connection_id FROM bots WHERE id=$1", bot)
    await database.execute(
        """UPDATE model_connections
              SET kind='openai_compatible',base_url='https://voice.example.test/v1',status='ready'
            WHERE id=$1""",
        connection,
    )
    await database.execute(
        """UPDATE model_catalog
              SET state='available',operator_capabilities='{"realtime_voice":true}'
            WHERE model_connection_id=$1 AND model='text'""",
        connection,
    )
    vault = Vault([secrets.token_bytes(32)])
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        original_secret = await vault.store(
            work, space, owner.user_id, "model_key", "original-test-key"
        )
        await work.connection.execute(
            "UPDATE model_connections SET auth_kind='api_key',secret_id=$2 WHERE id=$1",
            connection,
            original_secret,
        )
        await work.commit()
    original_voice = json.dumps(
        {"live": {"connectionId": str(connection), "model": "text", "voice": "alloy"}}
    )
    await database.execute("UPDATE bots SET voice=$2 WHERE id=$1", bot, original_voice)
    resolver = RealtimeResolver(app_pool, vault, DEFAULT)
    plan = await resolver.call(space, owner.user_id, thread)
    assert plan.authorization is not None
    await resolver.revalidate(plan.authorization)
    # A bot with a live face is told the person can see it; one without, or where the server does
    # not allow live faces, is not.
    seen = "The person can see your live face when video is on in this call."
    assert seen not in plan.instructions
    # VoiceService.CallInstructions (VoiceCallWorkTests): who the voice speaks for, then what the
    # bot is for, then how it hands work to the run, ending with how a spoken reply is given.
    # The bot's own instructions stay with its runs, not the voice.
    await database.execute(
        "UPDATE bots SET name='Inbox Desk',description_for_bots=' Helps triage the inbox. ',"
        "instructions='Answer briefly.' WHERE id=$1",
        bot,
    )
    described = (await resolver.call(space, owner.user_id, thread)).instructions
    assert described.startswith("You are Inbox Desk, the bot this person called.")
    assert "Use Inbox Desk when asked who you are." in described
    assert "\n\nBot description (use this to explain your role):\nHelps triage the inbox." in (
        described
    )
    assert "\n\nBot instructions:\nAnswer briefly." not in described
    assert described.endswith(
        "The person is hearing this reply, not reading it. Answer in short plain sentences. "
        "No lists, tables, code or links unless asked."
    )
    await database.execute(
        """UPDATE bots SET avatar=jsonb_build_object('simli_face_id',$2::text) WHERE id=$1""",
        bot,
        "00000000-0000-0000-0000-0000000000fa",
    )
    assert seen in (await resolver.call(space, owner.user_id, thread)).instructions
    without_faces = RealtimeResolver(
        app_pool, vault, Policy.resolve(overrides={"AllowLiveAvatars": "false"})
    )
    assert seen not in (await without_faces.call(space, owner.user_id, thread)).instructions
    await database.execute("UPDATE bots SET avatar='{}' WHERE id=$1", bot)

    alternate_connection = UUID("00000000-0000-0000-0000-000000000123")
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,base_url,auth_kind,credential_scope,status)
           VALUES($1,$2,'Alternate','openai_compatible','https://other.example.test/v1',
                  'none','space','ready')""",
        alternate_connection,
        space,
    )
    await database.execute(
        """INSERT INTO model_catalog
           (space_id,model_connection_id,model,display_name,state,capabilities,
            operator_capabilities,last_seen_at)
           VALUES($1,$2,'other-live','Other live','available','{}',
                  '{"realtime_voice":true}',now())""",
        space,
        alternate_connection,
    )
    await database.execute(
        "UPDATE bots SET voice=$2 WHERE id=$1",
        bot,
        json.dumps(
            {
                "live": {
                    "connectionId": str(alternate_connection),
                    "model": "other-live",
                    "voice": "alloy",
                }
            }
        ),
    )
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)
    await database.execute("UPDATE bots SET voice=$2 WHERE id=$1", bot, original_voice)

    await database.execute(
        """INSERT INTO model_catalog
           (space_id,model_connection_id,model,display_name,state,capabilities,
            operator_capabilities,last_seen_at)
           VALUES($1,$2,'other-model','Other model','available','{}',
                  '{"realtime_voice":true}',now())""",
        space,
        connection,
    )
    await database.execute(
        "UPDATE bots SET voice=$2 WHERE id=$1",
        bot,
        json.dumps(
            {
                "live": {
                    "connectionId": str(connection),
                    "model": "other-model",
                    "voice": "alloy",
                }
            }
        ),
    )
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)
    await database.execute("UPDATE bots SET voice=$2 WHERE id=$1", bot, original_voice)

    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        replacement = await vault.store(
            work, space, owner.user_id, "model_key", "replacement-test-key"
        )
        await work.connection.execute(
            "UPDATE model_connections SET secret_id=$2 WHERE id=$1", connection, replacement
        )
        await work.commit()
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)
    await database.execute(
        "UPDATE model_connections SET secret_id=$2 WHERE id=$1", connection, original_secret
    )

    await database.execute("UPDATE bots SET status='paused' WHERE id=$1", bot)
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)
    await database.execute("UPDATE bots SET status='active' WHERE id=$1", bot)

    await database.execute("UPDATE threads SET origin='delegation' WHERE id=$1", thread)
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)
    await database.execute("UPDATE threads SET origin='chat' WHERE id=$1", thread)

    await database.execute("UPDATE threads SET archived_at=now() WHERE id=$1", thread)
    with pytest.raises(RealtimeUnavailable, match="no longer authorized"):
        await resolver.revalidate(plan.authorization)


async def test_revoked_realtime_call_does_not_write_pending_transcript(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = UUID(
            (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
        )
    connection = await database.fetchval("SELECT model_connection_id FROM bots WHERE id=$1", bot)
    await database.execute(
        """UPDATE model_connections
              SET kind='openai_compatible',base_url='https://voice.example.test/v1',status='ready'
            WHERE id=$1""",
        connection,
    )
    await database.execute(
        """UPDATE model_catalog
              SET state='available',operator_capabilities='{"realtime_voice":true}'
            WHERE model_connection_id=$1 AND model='text'""",
        connection,
    )
    await database.execute(
        "UPDATE bots SET voice=$2 WHERE id=$1",
        bot,
        json.dumps({"live": {"connectionId": str(connection), "model": "text", "voice": "alloy"}}),
    )
    wire = GuardWire()

    async def open_wire(plan: RealtimePlan) -> GuardWire:
        del plan
        return wire

    realtime = RealtimeCallProvider(
        RealtimeResolver(app_pool, Vault([secrets.token_bytes(32)]), DEFAULT), open_wire
    )
    accounts = Accounts(app_pool)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(calls.call_routes(Authentication(accounts, tickets), app_pool, realtime))
    token = tickets.issue("session", owner)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)
        if "person_said" in message.get("text", ""):
            await database.execute("UPDATE bots SET status='paused' WHERE id=$1", bot)

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    inputs.put_nowait({"type": "websocket.receive", "bytes": b"sample"})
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
    async with asyncio.timeout(5):
        await app(scope, inputs.get, send)

    assert any("person_said" in item.get("text", "") for item in sent)
    assert not any("bot_said" in item.get("text", "") for item in sent)
    assert sent[-1]["type"] == "websocket.close" and sent[-1]["code"] == 1008
    assert wire.closed
    assert await database.fetchval("SELECT count(*) FROM messages WHERE thread_id=$1", thread) == 0
