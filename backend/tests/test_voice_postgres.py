from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import Response

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.connectors.contracts import PairConnectorRequest
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.http import Boundary, Problem, problem_reply
from drover.policy import DEFAULT
from drover.vault import Vault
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
from drover.voice.routes import voice_routes


class FixedAuthentication(Authentication):
    def __init__(self, identity: Identity) -> None:
        self._identity = identity

    async def require(self, request: Request) -> Identity:
        del request
        return self._identity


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

    app.include_router(voice_routes(FixedAuthentication(identity), pool, vault, DEFAULT, providers))
    return app


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID]:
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
    failed = uuid4()
    await database.executemany(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status,base_url)
        VALUES($1,$2,$3,'gemini','none','space',$4,NULL)""",
        [
            (connection, space, "Realtime", "ready"),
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
    return owner, member, space, connection


async def test_voice_http_settings_options_and_provider_calls(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, connection = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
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
            "connectionId": None,
            "connectionName": "This server",
            "model": "server-stt",
            "voice": None,
            "isServer": True,
            "isPrivateAddress": False,
            "automatic": True,
        }
        assert body["speak"]["selected"]["voice"] == "heart"
        assert body["cellular"]["selected"] is None
        assert [source["model"] for source in body["cellular"]["sources"]] == ["gemini-live"]

        selected = {
            "connectionId": str(connection),
            "model": "gemini-live",
            "voice": "Kore",
        }
        saved = await client.put(
            f"{path}/settings",
            json={"listen": None, "speak": None, "live": selected},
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

        transcript = await client.post(
            f"{path}/transcribe", content=b"audio", headers={"content-type": "audio/wav"}
        )
        assert transcript.json() == {"text": "heard words"}
        assert speech.transcriptions == [(b"audio", "audio/wav", "server-stt")]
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
        assert spoken.content == b"firstsecond"
        assert spoken.headers["content-type"] == "audio/wav"
        assert spoken.headers["cache-control"] == "no-store"
        assert speech.speeches[0].voice == "heart"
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

        await database.execute(
            "UPDATE model_connections SET status='disabled' WHERE id=$1", connection
        )
        unavailable = (await client.get(f"{path}/options")).json()["cellular"]
        assert unavailable["sources"] == []
        assert unavailable["selected"]["connectionName"] == "Unavailable connection"
        assert unavailable["selected"]["model"] == "gemini-live"


async def test_avatar_http_keys_are_validated_encrypted_and_disconnected(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, _ = await _seed(database, app_pool)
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
    owner, _, space, connection = await _seed(database, app_pool)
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
        assert (
            await client.get(f"{path}/offer", headers=headers | {"origin": "https://evil.test"})
        ).status_code == 403
        assert (await client.get(f"{path}/offer")).status_code == 401
