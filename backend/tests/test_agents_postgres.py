"""PostgreSQL proofs for canonical history and opaque framework sessions."""

from __future__ import annotations

import io
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from agent_framework import (
    BaseChatClient,
    ChatMiddlewareLayer,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    Message,
    ResponseStream,
)
from agent_framework.observability import ChatTelemetryLayer
from PIL import Image

from drover.accounts.credentials import hash_password
from drover.agents import (
    AgentRuntime,
    ApprovalRequested,
    ApprovalResponse,
    CanonicalMessage,
    ImagePart,
    PostgresCanonicalHistory,
    PostgresSessionStore,
    RunFinished,
    RunRequest,
    SessionKey,
    TextPart,
    ToolCallDecision,
    ToolCallPart,
    ToolCallRequest,
    ToolDefinition,
    ToolOutcome,
    ToolResultPart,
)
from drover.agents.attachments import DocumentCheck, hydrate_documents
from drover.agents.images import ImageBudget, ImagePermissionCheck
from drover.data import DatabasePool
from drover.files.settings import FileSettings
from drover.files.storage import storage_key


@dataclass(frozen=True, slots=True)
class _World:
    user: UUID
    other_user: UUID
    space: UUID
    bot: UUID
    thread: UUID
    run: UUID

    @property
    def key(self) -> SessionKey:
        return SessionKey(
            str(self.space),
            str(self.user),
            str(self.thread),
            str(self.bot),
        )


class _ScriptedChatClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-postgres-tests"

    def __init__(self, turns: Sequence[Sequence[Content]]) -> None:
        super().__init__()
        self._turns = list(turns)
        self.requests: list[list[Message]] = []

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del options, kwargs
        self.requests.append(list(messages))
        if not self._turns:
            raise AssertionError("The scripted client received an unexpected model call.")
        update = ChatResponseUpdate(
            role="assistant",
            contents=self._turns.pop(0),
            finish_reason="stop",
        )
        if stream:
            return self._build_response_stream(_updates(update))

        async def response() -> ChatResponse[Any]:
            return ChatResponse.from_updates([update])

        return response()


class _Governor:
    def __init__(self) -> None:
        self.invoked: list[ToolCallRequest] = []

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        return ToolCallDecision("run")

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        return ToolOutcome({"answer": 42})


async def _updates(update: ChatResponseUpdate) -> AsyncIterator[ChatResponseUpdate]:
    yield update


async def _seed(database: asyncpg.Connection[asyncpg.Record]) -> _World:
    world = _World(*(uuid4() for _ in range(6)))
    for user in (world.user, world.other_user):
        email = f"{user}@example.test"
        await database.execute(
            """INSERT INTO users
               (id,email,normalized_email,user_name,normalized_user_name,password_hash,
                security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
                lockout_enabled,access_failed_count)
               VALUES($1,$2,$3,$2,$3,$4,$5,false,false,false,true,0)""",
            user,
            email,
            email.upper(),
            hash_password(secrets.token_urlsafe(20)),
            secrets.token_hex(16),
        )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Sample',$2)",
        world.space,
        f"sample-{world.space.hex}",
    )
    connection = uuid4()
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Scripted','openai_compatible','none','space','ready')""",
        connection,
        world.space,
    )
    await database.execute(
        """INSERT INTO bots
           (id,space_id,name,handle,description_for_bots,instructions,
            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Bot','bot','','',$3,'scripted','none','active',0,$4)""",
        world.bot,
        world.space,
        connection,
        world.user,
    )
    await database.execute(
        """INSERT INTO threads
           (id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        world.thread,
        world.space,
        world.user,
        world.bot,
    )
    await database.execute(
        """INSERT INTO runs
           (id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
            depth,status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0)""",
        world.run,
        world.space,
        world.thread,
        world.bot,
        world.user,
    )
    await database.execute(
        """INSERT INTO messages
           (id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
        uuid4(),
        world.space,
        world.user,
        world.thread,
        json.dumps([{"type": "text", "text": "Hello"}]),
    )
    return world


async def test_postgres_session_round_trip_and_audience_isolation(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    store = PostgresSessionStore(app_pool)
    state: dict[str, object] = {
        "type": "session",
        "session_id": "session-1",
        "state": {"pending": [{"id": "approval-1"}]},
    }

    await store.save(world.key, state)

    assert await store.load(world.key) == state
    assert (
        await database.fetchval(
            "SELECT framework_version FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2",
            world.thread,
            world.bot,
        )
        == "python:1.29.0"
    )
    other = SessionKey(
        str(world.space),
        str(world.other_user),
        str(world.thread),
        str(world.bot),
    )
    assert await store.load(other) is None

    await database.execute(
        """UPDATE agent_sessions
              SET state=$3::json,framework_version=$4
            WHERE thread_id=$1 AND bot_id=$2""",
        world.thread,
        world.bot,
        json.dumps({"legacy": True}),
        "1.29.0",
    )

    assert await store.load(world.key) is None
    preserved = await database.fetchrow(
        """SELECT state::text AS state,framework_version
             FROM agent_sessions
            WHERE thread_id=$1 AND bot_id=$2""",
        world.thread,
        world.bot,
    )
    assert preserved is not None
    assert json.loads(preserved["state"]) == {"legacy": True}
    assert preserved["framework_version"] == "1.29.0"


async def test_postgres_canonical_history_uses_existing_message_schema(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    history = PostgresCanonicalHistory(app_pool, world.key, str(world.run))

    assert (await history.load())[0].parts == [TextPart("Hello")]
    await history.append(
        [
            CanonicalMessage(
                "assistant",
                [
                    ToolCallPart("call-1", "lookup", {"query": "answer"}),
                ],
            ),
            CanonicalMessage(
                "tool",
                [ToolResultPart("call-1", {"answer": 42}, False)],
            ),
            CanonicalMessage("assistant", [TextPart("It is 42.")]),
        ]
    )

    messages = await history.load()
    assert [message.role for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert messages[-1].parts == [TextPart("It is 42.")]
    rows = await database.fetch(
        "SELECT role,parts FROM messages WHERE thread_id=$1 ORDER BY position",
        world.thread,
    )
    assert json.loads(rows[1]["parts"])[0]["type"] == "tool_call"
    assert json.loads(rows[2]["parts"])[0]["type"] == "tool_result"

    await database.execute(
        "UPDATE threads SET context_from_position=2 WHERE id=$1",
        world.thread,
    )

    context = await history.load()
    assert [message.role for message in context] == ["tool", "assistant"]


async def test_postgres_history_keeps_user_image_references_but_not_assistant_files(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    user_file, assistant_file = uuid4(), uuid4()
    message = await database.fetchval(
        "SELECT id FROM messages WHERE thread_id=$1 AND role='user'",
        world.thread,
    )
    await database.execute(
        "UPDATE messages SET parts=$2::jsonb WHERE id=$1",
        message,
        json.dumps(
            [
                {
                    "type": "image",
                    "file_id": str(user_file),
                    "name": "user.png",
                    "media_type": "image/png",
                    "size": 100,
                    "width": 2,
                    "height": 3,
                }
            ]
        ),
    )
    await database.execute(
        """INSERT INTO messages
           (id,space_id,audience_user_id,thread_id,position,role,author_bot_id,parts)
           VALUES($1,$2,$3,$4,2,'assistant',$5,$6::jsonb)""",
        uuid4(),
        world.space,
        world.user,
        world.thread,
        world.bot,
        json.dumps([{"type": "image", "file_id": str(assistant_file), "name": "bot.png"}]),
    )

    history = await PostgresCanonicalHistory(app_pool, world.key, str(world.run)).load()

    assert history[0].parts == [ImagePart(user_file, "user.png", "image/png", 100, 2, 3)]
    assert all(not isinstance(part, ImagePart) for part in history[1].parts)


@pytest.mark.parametrize("pdf", [False, True])
async def test_image_permission_rechecks_model_and_attachment_before_inference(
    pdf: bool,
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    connection = await database.fetchval(
        "SELECT model_connection_id FROM bots WHERE id=$1",
        world.bot,
    )
    message = await database.fetchval(
        "SELECT id FROM messages WHERE thread_id=$1 AND role='user'",
        world.thread,
    )
    file = uuid4()
    await database.execute(
        """INSERT INTO model_catalog
           (space_id,model_connection_id,model,display_name,state,capabilities,last_seen_at)
           VALUES($1,$2,'scripted','Scripted','available','{"vision":true}'::jsonb,now())""",
        world.space,
        connection,
    )
    await database.execute(
        """INSERT INTO files
           (id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
            created_by_user_id,thread_id,message_id)
           VALUES($1,$2,$3,'key','picture.png','image/png',10,$4,$3,$5,$6)""",
        file,
        world.space,
        world.user,
        "0" * 64,
        world.thread,
        message,
    )
    if pdf:
        await database.execute("UPDATE files SET content_type='application/pdf' WHERE id=$1", file)
    hydrated = [
        CanonicalMessage(
            "user",
            [ImagePart(file, "picture.png", "image/png", 10, 2, 3, b"image", pdf_page=pdf)],
            str(message),
        )
    ]
    check = ImagePermissionCheck.for_messages(
        app_pool,
        space_id=world.space,
        user_id=world.user,
        thread_id=world.thread,
        bot_id=world.bot,
        connection_id=connection,
        model="scripted",
        messages=hydrated,
    )
    assert check is not None

    await check.before_inference()
    await database.execute(
        "UPDATE model_catalog SET operator_capabilities=$2::jsonb WHERE model_connection_id=$1",
        connection,
        json.dumps({"vision": False}),
    )
    with pytest.raises(PermissionError, match="no longer authorized"):
        await check.before_inference()
    await database.execute(
        "UPDATE model_catalog SET operator_capabilities='{}'::jsonb WHERE model_connection_id=$1",
        connection,
    )
    await database.execute("UPDATE messages SET shelved_at=now() WHERE id=$1", message)
    with pytest.raises(PermissionError):
        await check.before_inference()
    await database.execute("UPDATE messages SET shelved_at=NULL,withheld=true WHERE id=$1", message)
    with pytest.raises(PermissionError):
        await check.before_inference()
    await database.execute("UPDATE messages SET withheld=false WHERE id=$1", message)
    await check.before_inference()
    await database.execute("UPDATE files SET content_type='text/plain' WHERE id=$1", file)
    with pytest.raises(PermissionError):
        await check.before_inference()
    await database.execute(
        "UPDATE files SET content_type=$2 WHERE id=$1",
        file,
        "application/pdf" if pdf else "image/png",
    )
    await check.before_inference()
    await database.execute("UPDATE files SET message_id=NULL WHERE id=$1", file)
    with pytest.raises(PermissionError, match="no longer authorized"):
        await check.before_inference()


async def test_postgres_state_resumes_real_framework_approval_after_restart(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    world = await _seed(database)
    sessions = PostgresSessionStore(app_pool)
    history = PostgresCanonicalHistory(app_pool, world.key, str(world.run))
    tool = ToolDefinition(
        tool_id="tool-1",
        name="lookup",
        description="Look up a value.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
        requires_approval=True,
    )
    first_client = _ScriptedChatClient(
        [[Content.from_function_call("call-1", "lookup", arguments={"query": "answer"})]]
    )
    first = [
        event
        async for event in AgentRuntime().execute(
            RunRequest(str(world.run), world.key, await history.load(), [tool]),
            first_client,
            _Governor(),
            sessions,
            history,
        )
    ]
    approval = next(event for event in first if isinstance(event, ApprovalRequested))

    assert first[-1] == RunFinished("waiting")
    assert await sessions.load(world.key) is not None

    second_client = _ScriptedChatClient([[Content.from_text("Approved and finished.")]])
    second_governor = _Governor()
    resumed = [
        event
        async for event in AgentRuntime().execute(
            RunRequest(
                str(world.run),
                world.key,
                await history.load(),
                [tool],
                [ApprovalResponse(approval.request_id, True)],
            ),
            second_client,
            second_governor,
            sessions,
            history,
        )
    ]

    assert len(second_governor.invoked) == 1
    assert resumed[-1] == RunFinished("completed")
    assert sum(message.text == "Hello" for message in second_client.requests[0]) == 1
    assert (await history.load())[-1].parts == [TextPart("Approved and finished.")]


async def test_document_is_bound_to_the_visible_user_message_until_inference(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    tmp_path: Path,
) -> None:
    world = await _seed(database)
    message = await database.fetchval(
        "SELECT id FROM messages WHERE thread_id=$1 AND role='user'", world.thread
    )
    file = uuid4()
    key = storage_key(world.space, file)
    path = tmp_path / key
    path.parent.mkdir()
    path.write_text("private content")
    await database.execute(
        """INSERT INTO files
       (id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
        created_by_user_id,thread_id,message_id)
       VALUES($1,$2,$3,$4,'note.txt','text/plain',15,$5,$3,$6,$7)""",
        file,
        world.space,
        world.user,
        key,
        "0" * 64,
        world.thread,
        message,
    )
    await database.execute(
        "UPDATE messages SET parts=$2::jsonb WHERE id=$1",
        message,
        json.dumps([{"type": "file", "file_id": str(file), "name": "note.txt"}]),
    )
    history = await PostgresCanonicalHistory(app_pool, world.key, str(world.run)).load()

    async def open_files(
        budget: ImageBudget | None = None,
    ) -> tuple[list[CanonicalMessage], DocumentCheck | None]:
        return await hydrate_documents(
            app_pool,
            FileSettings(tmp_path),
            history,
            space=world.space,
            user=world.user,
            thread=world.thread,
            image_budget=budget,
        )

    opened, check = await open_files()
    assert check is not None
    part = opened[0].parts[0]
    assert isinstance(part, TextPart) and "private content" in part.text
    assert "private content" not in repr(history)
    await check.before_inference()
    await database.execute("UPDATE messages SET shelved_at=now() WHERE id=$1", message)
    with pytest.raises(PermissionError):
        await check.before_inference()
    await database.execute("UPDATE messages SET shelved_at=NULL,withheld=true WHERE id=$1", message)
    with pytest.raises(PermissionError):
        await check.before_inference()
    await database.execute("UPDATE messages SET withheld=false WHERE id=$1", message)
    await check.before_inference()
    buffer = io.BytesIO()
    Image.new("RGB", (24, 16), "red").save(buffer, format="PDF")
    path.write_bytes(buffer.getvalue())
    await database.execute(
        """UPDATE files SET name='scan.pdf', content_type='application/pdf',
           size=$2, sha256=$3 WHERE id=$1""",
        file,
        buffer.tell(),
        "1" * 64,
    )
    with pytest.raises(PermissionError):
        await check.before_inference()
    for cap in [None, ImageBudget(remaining=0), ImageBudget(encoded=1), ImageBudget(decoded=1)]:
        without, _ = await open_files(cap)
        assert not any(isinstance(p, ImagePart) for p in without[0].parts)
    budget = ImageBudget(remaining=1)
    scanned, scan_check = await open_files(budget)
    assert scan_check and not budget.remaining
    await scan_check.before_inference()
    picture = scanned[0].parts[-1]
    assert isinstance(picture, ImagePart) and picture.pdf_page and picture.file_id == file
    assert picture.data and picture.data.startswith(b"\xff\xd8")
    assert (picture.width, picture.height) == (24, 16)
    assert not any(isinstance(p, ImagePart) for p in history[0].parts)
    await database.execute("UPDATE files SET message_id=NULL WHERE id=$1", file)
    with pytest.raises(PermissionError):
        await scan_check.before_inference()
    with pytest.raises(PermissionError):
        await check.before_inference()
    unavailable, missing_check = await open_files()
    assert missing_check is None
    assert "private content" not in repr(unavailable)
