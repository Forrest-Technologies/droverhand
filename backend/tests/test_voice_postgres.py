from __future__ import annotations

import json
import secrets
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, ClassVar, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fixed_authentication import FixedAuthentication
from starlette.responses import Response

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.connectors.contracts import PairConnectorRequest
from drover.connectors.service import Connectors
from drover.data import DatabasePool, TenantContext, TenantScope, tenant_scope_is_open
from drover.http import Boundary, Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.providers import ProviderConfig
from drover.vault import Vault
from drover.voice import service as voice_service_module
from drover.voice.cellular import CellularQueue, cellular_routes
from drover.voice.protocols import (
    CellularOffer,
    LiveCallInput,
    LiveCallOutput,
    SpeechRequest,
    VoiceOption,
)
from drover.voice.providers import (
    OperatorSpeechProvider,
    SimliHttpProvider,
    TalkingAvatarHttpProvider,
    VoiceProviders,
)
from drover.voice.realtime import _history
from drover.voice.routes import voice_routes


class SyntheticSpeech(OperatorSpeechProvider):
    speech_model = "server-tts"
    speech_voice = "heart"
    transcription_model = "server-stt"

    def __init__(self) -> None:
        self.transcriptions: list[tuple[bytes, str, str]] = []
        self.speeches: list[SpeechRequest] = []

    @property
    def can_speak(self) -> bool:
        return True

    @property
    def can_transcribe(self) -> bool:
        return True

    async def voices(self, model: str) -> tuple[VoiceOption, ...]:
        return (VoiceOption("heart", "Heart"),) if model == self.speech_model else ()

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str:
        self.transcriptions.append((audio, media_type, model))
        return "heard words"

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        self.speeches.append(request)
        yield b"first"
        yield b"second"

    async def close(self) -> None:
        return None


class SyntheticConnectionSpeech:
    instances: ClassVar[list[SyntheticConnectionSpeech]] = []

    def __init__(self, config: ProviderConfig, connections: object = None) -> None:
        del connections
        assert not tenant_scope_is_open()
        self.config = config
        self.transcriptions: list[tuple[bytes, str, str]] = []
        self.speeches: list[SpeechRequest] = []
        self.closed = False
        self.instances.append(self)

    async def voices(self, model: str) -> tuple[VoiceOption, ...]:
        assert model == "speech-model"
        return (VoiceOption("voice-one", "Voice one"), VoiceOption("voice-two", "Voice two"))

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str:
        self.transcriptions.append((audio, media_type, model))
        return "connected words"

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        self.speeches.append(request)
        yield b"connected-first"
        yield b"-second"

    async def live_sample(self, model: str, voice: str | None) -> bytes:
        raise AssertionError((model, voice))

    async def close(self) -> None:
        self.closed = True


class SyntheticRealtime:
    def __init__(self) -> None:
        self.samples: list[tuple[UUID, UUID, UUID, str, str | None]] = []

    async def connect(
        self,
        space_id: UUID,
        user_id: UUID,
        thread_id: UUID,
        incoming: AsyncIterator[LiveCallInput],
    ) -> AsyncIterator[LiveCallOutput]:
        del space_id, user_id, thread_id, incoming
        if False:
            yield b""

    async def sample(
        self,
        space_id: UUID,
        user_id: UUID,
        connection_id: UUID,
        model: str,
        voice: str | None,
    ) -> bytes:
        self.samples.append((space_id, user_id, connection_id, model, voice))
        return b"pcm-sample"

    def voices(self, kind: str, model: str) -> tuple[VoiceOption, ...]:
        del model
        return (
            (VoiceOption("Kore", "Kore"), VoiceOption("Aoede", "Aoede"))
            if kind == "gemini"
            else (VoiceOption("alloy", "alloy"), VoiceOption("marin", "marin"))
        )


class SyntheticCellularSession:
    async def connect(
        self,
        identity: ConnectorIdentity,
        offer: CellularOffer,
        incoming: AsyncIterator[bytes],
    ) -> AsyncIterator[bytes]:
        del identity, offer, incoming
        if False:
            yield b""


class SyntheticSimli(SimliHttpProvider):
    face = uuid4()

    def __init__(self) -> None:
        self.keys: list[str] = []

    async def faces(self, key: str) -> tuple[tuple[UUID, str], ...]:
        self.keys.append(key)
        return ((self.face, "Sample face"),)

    async def close(self) -> None:
        return None


class SyntheticTalkingAvatar(TalkingAvatarHttpProvider):
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def check_key(self, key: str) -> str | None:
        self.keys.append(key)
        return "Talking Avatar rejected the API key." if key == "rejected" else None

    async def close(self) -> None:
        return None


def _app(
    pool: DatabasePool,
    vault: Vault,
    identity: Identity,
    providers: VoiceProviders,
    policy: Policy = DEFAULT,
) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    app.add_middleware(
        Boundary,
        max_voice_bytes=int(DEFAULT.values["MaxVoiceRecordingBytes"]),
    )
    app.add_exception_handler(Problem, problem_reply)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> Response:
        del error
        return problem_reply(request, Problem(400))

    app.include_router(
        voice_routes(FixedAuthentication(identity, pool), pool, vault, policy, providers)
    )
    return app


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID, UUID]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(f"{uuid4()}@voice.test", "Owner", secrets.token_urlsafe(24))
    member = await accounts.register(
        f"{uuid4()}@voice.test", "Member", secrets.token_urlsafe(24), None
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection = uuid4()
    speech = uuid4()
    failed = uuid4()
    await database.executemany(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status,base_url)
        VALUES($1,$2,$3,'gemini','none','space',$4,NULL)""",
        [
            (connection, space, "Realtime", "ready"),
            (speech, space, "Speech", "ready"),
            (failed, space, "Unavailable", "failed"),
        ],
    )
    await database.execute(
        """INSERT INTO model_catalog
        (space_id,model_connection_id,model,display_name,state,capabilities,
         operator_capabilities,last_seen_at)
        VALUES($1,$2,'gemini-live','Gemini Live','available','{}',
               '{"realtime_voice":true}',now()),
              ($1,$2,'missing-live','Missing Live','missing','{}',
               '{"realtime_voice":true}',now())""",
        space,
        connection,
    )
    await database.execute(
        """INSERT INTO model_catalog
        (space_id,model_connection_id,model,display_name,state,capabilities,
         operator_capabilities,last_seen_at)
        VALUES($1,$2,'failed-live','Failed Live','available','{}',
               '{"realtime_voice":true}',now())""",
        space,
        failed,
    )
    await database.execute(
        """UPDATE model_connections
        SET kind='openai_compatible',base_url='https://speech.example.test/v1'
        WHERE id=$1""",
        speech,
    )
    await database.execute(
        """INSERT INTO model_catalog
        (space_id,model_connection_id,model,display_name,state,capabilities,
         operator_capabilities,last_seen_at)
        VALUES($1,$2,'speech-model','Speech','available','{}',
               '{"speech_to_text":true,"text_to_speech":true}',now())""",
        space,
        speech,
    )
    return owner, member, space, connection, speech


async def test_voice_http_settings_options_and_provider_calls(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, member, space, connection, speech_connection = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    connection_key = secrets.token_urlsafe(32)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        secret = await vault.store(
            work,
            space,
            owner.user_id,
            "model_key",
            connection_key,
        )
        await work.connection.execute(
            "UPDATE model_connections SET auth_kind='api_key',secret_id=$2 WHERE id=$1",
            speech_connection,
            secret,
        )
        await work.commit()
    SyntheticConnectionSpeech.instances.clear()
    monkeypatch.setattr(
        voice_service_module,
        "ConnectionSpeechProvider",
        SyntheticConnectionSpeech,
    )
    speech = SyntheticSpeech()
    realtime = SyntheticRealtime()
    providers = VoiceProviders(
        speech,
        SyntheticSimli(),
        SyntheticTalkingAvatar(),
        (),
        cast(Any, realtime),
    )
    path = f"/api/spaces/{space}/voice"
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, vault, owner, providers)),
            base_url="https://voice.test",
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, vault, member, providers)),
            base_url="https://voice.test",
        ) as member_client,
    ):
        options = await client.get(f"{path}/options")
        assert options.status_code == 200
        body = options.json()
        assert [source["model"] for source in body["live"]["sources"]] == [
            "gemini-live",
            "failed-live",
        ]
        assert body["listen"]["selected"] == {
            "connectionId": str(speech_connection),
            "connectionName": "Speech",
            "model": "speech-model",
            "voice": None,
            "isServer": False,
            "isPrivateAddress": False,
            "automatic": True,
        }
        assert body["speak"]["selected"]["model"] == "speech-model"
        assert body["speak"]["selected"]["voice"] is None
        assert body["speak"]["sources"][-1]["connectionName"] == "This server"
        assert body["cellular"]["selected"] is None
        assert [source["model"] for source in body["cellular"]["sources"]] == ["gemini-live"]

        selected = {
            "connectionId": str(connection),
            "model": "gemini-live",
            "voice": "Kore",
        }
        speech_selected = {
            "connectionId": str(speech_connection),
            "model": "speech-model",
            "voice": "voice-one",
        }
        saved = await client.put(
            f"{path}/settings",
            json={"listen": speech_selected, "speak": speech_selected, "live": selected},
        )
        assert saved.status_code == 200
        assert (
            saved.json()["live"]["selected"] | {"voice": "Kore"} == saved.json()["live"]["selected"]
        )
        cellular = await client.put(f"{path}/cellular", json={"choice": selected})
        assert cellular.status_code == 200
        assert cellular.json()["cellular"]["selected"]["automatic"] is False
        unsupported_voice = selected | {"voice": "not-a-gemini-voice"}
        assert (
            await client.put(f"{path}/cellular", json={"choice": unsupported_voice})
        ).status_code == 400
        assert (
            await member_client.put(
                f"{path}/settings", json={"listen": None, "speak": None, "live": None}
            )
        ).status_code == 403

        voices = await client.get(f"{path}/voices", params={"model": "server-tts"})
        assert voices.json() == [{"id": "heart", "name": "Heart"}]
        live_voices = await client.get(
            f"{path}/voices",
            params={"connectionId": str(connection), "model": "gemini-live"},
        )
        assert live_voices.json() == [
            {"id": "Kore", "name": "Kore"},
            {"id": "Aoede", "name": "Aoede"},
        ]
        connected_voices = await client.get(
            f"{path}/voices",
            params={"connectionId": str(speech_connection), "model": "speech-model"},
        )
        assert connected_voices.json() == [
            {"id": "voice-one", "name": "Voice one"},
            {"id": "voice-two", "name": "Voice two"},
        ]

        transcript = await client.post(
            f"{path}/transcribe", content=b"audio", headers={"content-type": "audio/wav"}
        )
        assert transcript.json() == {"text": "connected words"}
        assert speech.transcriptions == []
        assert (
            await client.post(
                f"{path}/transcribe", content=b"not audio", headers={"content-type": "text/plain"}
            )
        ).status_code == 400

        spoken = await client.post(
            f"{path}/speak",
            json={"text": "Read this", "voice": "heart", "format": "wav"},
        )
        assert spoken.status_code == 200
        assert spoken.content == b"connected-first-second"
        assert spoken.headers["content-type"] == "audio/wav"
        assert spoken.headers["cache-control"] == "no-store"
        assert speech.speeches == []
        assert (
            await client.post(
                f"{path}/speak",
                json={"messageId": str(uuid4()), "text": "both are invalid"},
            )
        ).status_code == 400

        sample = await client.post(
            f"{path}/live-sample",
            json={"connectionId": str(connection), "model": "gemini-live", "voice": "Kore"},
        )
        assert sample.status_code == 200
        assert sample.content == b"pcm-sample"
        assert sample.headers["content-type"] == "audio/pcm"
        automatic_sample = await client.post(f"{path}/live-sample")
        assert automatic_sample.status_code == 200
        assert automatic_sample.content == b"pcm-sample"
        assert realtime.samples == [
            (space, owner.user_id, connection, "gemini-live", "Kore"),
            (space, owner.user_id, connection, "gemini-live", "Kore"),
        ]
        assert SyntheticConnectionSpeech.instances
        assert all(
            provider.config.api_key == connection_key
            for provider in SyntheticConnectionSpeech.instances
        )
        assert all(
            connection_key not in repr(provider.config)
            for provider in SyntheticConnectionSpeech.instances
        )
        assert all(provider.closed for provider in SyntheticConnectionSpeech.instances)
        assert any(provider.transcriptions for provider in SyntheticConnectionSpeech.instances)
        assert any(provider.speeches for provider in SyntheticConnectionSpeech.instances)

        before_disable = len(SyntheticConnectionSpeech.instances)
        await database.execute(
            "UPDATE model_connections SET secret_id=NULL WHERE id=$1", speech_connection
        )
        assert (
            await client.post(
                f"{path}/transcribe", content=b"audio", headers={"content-type": "audio/wav"}
            )
        ).status_code == 409
        assert len(SyntheticConnectionSpeech.instances) == before_disable

        await database.execute(
            "UPDATE model_connections SET secret_id=$2 WHERE id=$1", speech_connection, secret
        )
        await database.execute(
            "UPDATE model_connections SET status='disabled' WHERE id=$1", speech_connection
        )
        assert (
            await client.post(
                f"{path}/transcribe", content=b"audio", headers={"content-type": "audio/wav"}
            )
        ).status_code == 409
        assert len(SyntheticConnectionSpeech.instances) == before_disable
        reset = await client.put(
            f"{path}/settings",
            json={"listen": None, "speak": None, "live": selected},
        )
        assert reset.status_code == 200
        server_transcript = await client.post(
            f"{path}/transcribe", content=b"server", headers={"content-type": "audio/wav"}
        )
        assert server_transcript.json() == {"text": "heard words"}
        assert speech.transcriptions == [(b"server", "audio/wav", "server-stt")]

        await database.execute(
            "UPDATE model_connections SET status='disabled' WHERE id=$1", connection
        )
        unavailable = (await client.get(f"{path}/options")).json()["cellular"]
        assert unavailable["sources"] == []
        assert unavailable["selected"]["connectionName"] == "Unavailable connection"
        assert unavailable["selected"]["model"] == "gemini-live"


async def _bot(
    database: asyncpg.Connection[Any], space: UUID, owner: UUID, connection: UUID
) -> UUID:
    bot = uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,$3,$3,'','',$4,'chat-model','none','active',0,$5)""",
        bot,
        space,
        f"bot-{bot.hex}",
        connection,
        owner,
    )
    return bot


async def _thread(database: asyncpg.Connection[Any], space: UUID, owner: UUID, bot: UUID) -> UUID:
    thread = uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        thread,
        space,
        owner,
        bot,
    )
    return thread


async def _message(
    database: asyncpg.Connection[Any],
    space: UUID,
    owner: UUID,
    thread: UUID,
    author_bot: UUID | None,
    *parts: dict[str, object],
) -> UUID:
    message = uuid4()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,author_user_id,
           author_bot_id,parts,position)
           SELECT $1,$2,$3,$4,$5,$6,$7,$8::jsonb,coalesce(max(position),0)+1
           FROM messages WHERE thread_id=$4""",
        message,
        space,
        owner,
        thread,
        "user" if author_bot is None else "assistant",
        owner if author_bot is None else None,
        author_bot,
        json.dumps(list(parts)),
    )
    return message


def _text(text: str) -> dict[str, object]:
    return {"type": "text", "text": text}


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        # The oldest message is the one left out, and what is kept reads in the order it was said.
        (("a" * 3_000, "b" * 3_000, "c" * 3_000, "d"), ("b" * 3_000, "c" * 3_000, "d")),
        # Only whole messages, and none older than one that does not fit.
        (("a", "b" * 7_999, "c" * 2), ("c" * 2,)),
        (("a" * 4_000, "b" * 4_000), ("a" * 4_000, "b" * 4_000)),
        # The newest message is cut when it alone is too long.
        (("a", "b" * 8_001), ("b" * 8_000,)),
        (tuple(str(number) for number in range(25)), tuple(str(n) for n in range(5, 25))),
    ],
    ids=["newest", "whole", "exact", "cut", "twenty"],
)
async def test_a_call_is_given_the_newest_messages_that_fit(
    said: tuple[str, ...],
    heard: tuple[str, ...],
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, connection, _ = await _seed(database, app_pool)
    bot = await _bot(database, space, owner.user_id, connection)
    thread = await _thread(database, space, owner.user_id, bot)
    for number, text in enumerate(said):
        await _message(
            database, space, owner.user_id, thread, bot if number % 2 else None, _text(text)
        )

    history = await _history(database, thread)

    assert tuple(text for _, text in history) == heard
    roles = ["assistant" if number % 2 else "user" for number in range(len(said))]
    assert [role for role, _ in history] == roles[-len(heard) :]


async def _bot_speaks_as(
    database: asyncpg.Connection[Any],
    bot: UUID,
    connection: UUID,
    model: str,
    voice: str | None,
) -> None:
    # The stored form of a bot's voice: snake case keys, as the bot service writes them.
    await database.execute(
        "UPDATE bots SET voice=$2::jsonb WHERE id=$1",
        bot,
        json.dumps(
            {"speak": {"connection_id": str(connection), "model": model, "voice": voice}},
        ),
    )


def _speech_only() -> VoiceProviders:
    return VoiceProviders(None, SyntheticSimli(), SyntheticTalkingAvatar(), ())


async def test_a_message_is_read_aloud_as_it_should_be_heard(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, member, space, _, speech = await _seed(database, app_pool)
    bot = await _bot(database, space, owner.user_id, speech)
    thread = await _thread(database, space, owner.user_id, bot)
    address = "https://example.test/" + "a" * 80
    reply = await _message(
        database,
        space,
        owner.user_id,
        thread,
        bot,
        {"type": "reasoning", "text": "secret thought"},
        _text(f"  ## Status\n\nTwo things are **waiting**. See [the log]({address}).  "),
        {"type": "tool_call", "tool_name": "lookup", "arguments": {"q": "secret argument"}},
        _text("   "),
        _text("```\nsecret code\n```\n"),
    )
    marks_only = await _message(database, space, owner.user_id, thread, bot, _text("---"))
    SyntheticConnectionSpeech.instances.clear()
    monkeypatch.setattr(voice_service_module, "ConnectionSpeechProvider", SyntheticConnectionSpeech)
    heard = "Status\n\nTwo things are waiting. See the log.\n\n(a block of code)"
    # The limit counts what is heard, not the longer text on the screen.
    policy = Policy.resolve(overrides={"MaxReadAloudCharacters": str(len(heard))})
    vault = Vault([secrets.token_bytes(32)])
    path = f"/api/spaces/{space}/voice/speak"
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, vault, owner, _speech_only(), policy)),
            base_url="https://voice.test",
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=_app(app_pool, vault, member, _speech_only(), policy)
            ),
            base_url="https://voice.test",
        ) as member_client,
    ):
        spoken = await client.post(path, json={"messageId": str(reply), "voice": "voice-two"})
        assert spoken.status_code == 200, spoken.text
        [provider] = SyntheticConnectionSpeech.instances
        assert [request.text for request in provider.speeches] == [heard]

        nothing = await client.post(path, json={"messageId": str(marks_only)})
        assert nothing.status_code == 400
        # Another member cannot hear a private conversation.
        hidden = await member_client.post(path, json={"messageId": str(reply)})
        assert hidden.status_code == 404
        assert len(SyntheticConnectionSpeech.instances) == 1

        # A sample is read as it was typed.
        sample = await client.post(path, json={"text": "**Good** day.", "voice": "voice-two"})
        assert sample.status_code == 200
        assert SyntheticConnectionSpeech.instances[-1].speeches[0].text == "**Good** day."


async def test_a_bots_message_is_read_in_that_bots_voice(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _, space, _, speech = await _seed(database, app_pool)
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
           capabilities,operator_capabilities,last_seen_at)
           VALUES($1,$2,'bot-speech-model','Bot speech','available','{}',
                  '{"text_to_speech":true}',now())""",
        space,
        speech,
    )
    await database.execute(
        "UPDATE spaces SET settings=jsonb_set(settings,'{voice}',$2::jsonb) WHERE id=$1",
        space,
        json.dumps(
            {
                "speak": {
                    "connection_id": str(speech),
                    "model": "speech-model",
                    "voice": "space-voice",
                }
            }
        ),
    )
    plain_bot = await _bot(database, space, owner.user_id, speech)
    author = await _bot(database, space, owner.user_id, speech)
    await _bot_speaks_as(database, author, speech, "bot-speech-model", "bot-voice")
    # The author speaks in its own voice even in another bot's conversation.
    thread = await _thread(database, space, owner.user_id, plain_bot)
    reply = await _message(database, space, owner.user_id, thread, author, _text("Hello."))
    other = await _message(database, space, owner.user_id, thread, plain_bot, _text("Hello."))
    asked = await _message(database, space, owner.user_id, thread, None, _text("Hello."))
    SyntheticConnectionSpeech.instances.clear()
    monkeypatch.setattr(voice_service_module, "ConnectionSpeechProvider", SyntheticConnectionSpeech)
    path = f"/api/spaces/{space}/voice/speak"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=_app(app_pool, Vault([secrets.token_bytes(32)]), owner, _speech_only())
        ),
        base_url="https://voice.test",
    ) as client:

        async def heard(body: dict[str, str]) -> tuple[str, str | None]:
            response = await client.post(path, json=body)
            assert response.status_code == 200, response.text
            [request] = SyntheticConnectionSpeech.instances[-1].speeches
            return request.model, request.voice

        message = {"messageId": str(reply)}
        assert await heard(message) == ("bot-speech-model", "bot-voice")
        assert await heard(message | {"voice": "   "}) == ("bot-speech-model", "bot-voice")
        assert await heard({"text": "Hello.", "voice": "  "}) == ("speech-model", "space-voice")
        assert await heard(message | {"voice": "asked-voice"}) == (
            "bot-speech-model",
            "asked-voice",
        )
        assert await heard({"messageId": str(other)}) == ("speech-model", "space-voice")
        assert await heard({"messageId": str(asked)}) == ("speech-model", "space-voice")
        assert await heard({"text": "Hello."}) == ("speech-model", "space-voice")
        assert await heard(
            {"text": "Hello.", "connectionId": str(speech), "model": "speech-model"}
        ) == ("speech-model", "voice-one")

        # A bot's model that is no longer offered gives way to the space's choice.
        await database.execute(
            "UPDATE model_catalog SET state='missing' WHERE model='bot-speech-model'"
        )
        assert await heard(message) == ("speech-model", "space-voice")

        # A bot's choice with no voice takes its model's first voice, not the space's.
        await _bot_speaks_as(database, author, speech, "speech-model", None)
        assert await heard(message) == ("speech-model", "voice-one")


async def test_avatar_http_keys_are_validated_encrypted_and_disconnected(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, _, _ = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    simli = SyntheticSimli()
    talking = SyntheticTalkingAvatar()
    providers = VoiceProviders(None, simli, talking, ())
    path = f"/api/spaces/{space}/voice"
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, vault, owner, providers)),
            base_url="https://voice.test",
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, vault, member, providers)),
            base_url="https://voice.test",
        ) as member_client,
    ):
        assert (await client.get(f"{path}/simli/")).json() == {
            "available": True,
            "connected": False,
        }
        assert (await client.get(f"{path}/simli")).status_code == 200
        assert (await member_client.get(f"{path}/simli/")).status_code == 403
        assert (
            await client.put(f"{path}/simli/key", json={"apiKey": " bad key "})
        ).status_code == 400
        saved = await client.put(f"{path}/simli/key", json={"apiKey": "simli-secret"})
        assert saved.json() == {"available": True, "connected": True}
        encrypted = await database.fetchval(
            "SELECT ciphertext FROM secrets WHERE space_id=$1 AND kind='simli_key'", space
        )
        assert b"simli-secret" not in encrypted
        assert (await client.get(f"{path}/simli/faces")).json() == [
            {"id": str(simli.face), "name": "Sample face"}
        ]
        assert (await client.delete(f"{path}/simli/key")).json() == {
            "available": True,
            "connected": False,
        }
        assert (await client.get(f"{path}/simli/faces")).status_code == 400

        assert (
            await client.put(f"{path}/talking-avatar/key", json={"apiKey": "rejected"})
        ).status_code == 400
        connected = await client.put(f"{path}/talking-avatar/key", json={"apiKey": "avatar-secret"})
        assert connected.json() == {"available": True, "connected": True}
        assert (await client.get(f"{path}/talking-avatar/")).json() == {
            "available": True,
            "connected": True,
        }
        assert (await client.get(f"{path}/talking-avatar")).status_code == 200
        assert (await client.delete(f"{path}/talking-avatar/key")).json() == {
            "available": True,
            "connected": False,
        }


async def test_cellular_http_poll_offer_and_readiness_require_current_connector(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, connection, _ = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    service = Connectors(app_pool, DEFAULT)
    pairing = await service.create_pairing(space, owner.user_id)
    paired = await service.pair(
        PairConnectorRequest(code=pairing.code, name="Phone", platform="android", version="1")
    )
    authentication = ConnectorAuthentication(app_pool, tickets)
    token = cast(str, authentication.issue(paired.identity)["accessToken"])
    queue = CellularQueue(DEFAULT)
    app = FastAPI(redirect_slashes=False)
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(cellular_routes(authentication, queue, SyntheticCellularSession(), DEFAULT))
    headers = {"authorization": f"Bearer {token}"}
    poll = {"build": "android-verified", "session": str(uuid4()), "wait": False}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://voice.test"
    ) as client:
        path = "/api/connector/cellular/v1"
        assert (await client.post(f"{path}/poll", headers=headers, json=poll)).status_code == 204
        assert (await client.get(f"{path}/offer", headers=headers)).status_code == 404
        offer = await queue.place(
            paired.identity,
            uuid4(),
            connection,
            "gemini-live",
            "Kore",
            "+14155550123",
        )
        offered = await client.get(f"{path}/offer", headers=headers)
        assert offered.status_code == 200
        assert offered.json() == {
            "requestId": str(offer.request_id),
            "connectorId": str(paired.identity.connector_id),
            "spaceId": str(space),
            "connectionId": str(connection),
            "model": "gemini-live",
            "voice": "Kore",
            "destination": "+14155550123",
            "verifiedBuild": "android-verified",
            "expiresAt": offer.expires_at,
        }
        assert (await client.get(f"{path}/call", headers=headers)).status_code == 426
        assert (await client.get(f"{path}/media", headers=headers)).status_code == 426
        assert (
            await client.get(f"{path}/offer", headers=headers | {"origin": "https://evil.test"})
        ).status_code == 403
        assert (await client.get(f"{path}/offer")).status_code == 401
