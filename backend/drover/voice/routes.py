"""HTTP composition for voice settings, transcription, synthesis and avatars."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.vault import Vault
from drover.voice.avatars import avatar_routes
from drover.voice.call_faces import CallFaces
from drover.voice.calls import call_routes
from drover.voice.contracts import (
    CellularVoiceRequest,
    LiveSampleRequest,
    SpeakRequest,
    VoiceSettingsRequest,
)
from drover.voice.providers import VoiceProviders
from drover.voice.service import SpokenAudio, VoiceService


class _SpokenReply(StreamingResponse):
    """Audio read aloud. It gives the speech client back however the answer ends."""

    def __init__(self, audio: SpokenAudio, media_type: str) -> None:
        super().__init__(
            audio,
            media_type=media_type,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )
        self._audio = audio

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._audio.close()


def voice_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    providers: VoiceProviders,
) -> APIRouter:
    router = APIRouter()
    voice = APIRouter(prefix="/api/spaces/{space_id:uuid}/voice")
    service = VoiceService(
        pool, vault, policy, providers.speech, providers.realtime, providers.connections
    )

    async def access(request: Request, space: UUID, *, write: bool = False) -> UUID:
        identity, role = await auth.require_member(request, space)
        if write and role not in {"owner", "admin"}:
            raise Problem(403)
        return identity.user_id

    @voice.get("/options")
    async def options(request: Request, space_id: UUID) -> dict[str, object]:
        user = await access(request, space_id)
        return await service.options(space_id, user)

    @voice.put("/settings")
    async def settings(
        request: Request, space_id: UUID, body: VoiceSettingsRequest
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        return await service.save(space_id, user, body)

    @voice.put("/cellular")
    async def cellular(
        request: Request, space_id: UUID, body: CellularVoiceRequest
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        return await service.save_cellular(space_id, user, body.choice)

    @voice.get("/voices")
    async def voices(
        request: Request,
        space_id: UUID,
        model: str,
        connectionId: UUID | None = None,
    ) -> list[dict[str, str]]:
        user = await access(request, space_id)
        return await service.voices(space_id, user, connectionId, model)

    @voice.post("/transcribe")
    async def transcribe(request: Request, space_id: UUID) -> dict[str, str]:
        user = await access(request, space_id)
        maximum = _limit(policy.values["MaxVoiceRecordingBytes"])
        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > maximum:
                raise Problem(413, f"A recording may be at most {maximum} bytes.")
            audio.extend(chunk)
        text = await service.transcribe(
            space_id, user, bytes(audio), request.headers.get("content-type")
        )
        return {"text": text}

    @voice.post("/speak", response_model=None)
    async def speak(request: Request, space_id: UUID, body: SpeakRequest) -> StreamingResponse:
        user = await access(request, space_id)
        media_type, audio = await service.prepare_speech(
            space_id,
            user,
            message_id=body.messageId,
            text=body.text,
            voice=body.voice,
            format_name=body.format,
            connection_id=body.connectionId,
            model=body.model,
        )
        return _SpokenReply(audio, media_type)

    @voice.post("/live-sample", response_model=None)
    async def live_sample(
        request: Request,
        space_id: UUID,
        body: LiveSampleRequest | None = None,
    ) -> Response:
        user = await access(request, space_id)
        sample = await service.live_sample(space_id, user, body)
        return Response(
            sample,
            media_type="audio/pcm",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    router.include_router(voice)
    faces = CallFaces(pool, vault, policy, providers.avatar_peer)
    router.include_router(
        call_routes(auth, pool, providers.realtime, faces.for_call, policy=policy)
    )
    router.include_router(
        avatar_routes(
            auth,
            pool,
            vault,
            policy,
            providers.simli,
            providers.talking_avatar,
        )
    )
    return router


def _limit(value: str) -> int:
    return 2_147_483_647 if value.casefold().replace(" ", "") == "nolimit" else int(value)
