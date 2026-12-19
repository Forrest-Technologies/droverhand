"""Bind a live face to the original thread, bot, provider and encrypted key."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.vault import Vault
from drover.voice.avatar_signaling import (
    AvatarFrame,
    AvatarSession,
    Peer,
    SimliSignalingProvider,
    TalkingAvatarSignalingProvider,
)
from drover.voice.media_worker import DEFAULT_LIMITS, VideoLimits
from drover.voice.video import Face, OpenFace

# Makes the receiving end of one face's media, held to the picture size and rate the client asked for.
type PeerFactory = Callable[[VideoLimits], Peer]


@dataclass(frozen=True, slots=True)
class Selection:
    provider: str
    face: str
    key: UUID
    revision: str


class ConnectedFace:
    def __init__(self, session: AvatarSession) -> None:
        self._session = session

    async def speak(self, pcm: bytes) -> None:
        await self._session.speak(pcm)

    async def clear(self) -> None:
        await self._session.interrupt()

    def video(self) -> AsyncIterator[AvatarFrame]:
        return self._session.video()


class CallFaces:
    def __init__(
        self, pool: DatabasePool, vault: Vault, policy: Policy, peer: PeerFactory | None
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._peer = peer
        self._policy = policy
        self._slot = asyncio.Lock()

    def for_call(
        self,
        space: UUID,
        user: UUID,
        thread: UUID,
        bot: UUID,
        limits: VideoLimits = DEFAULT_LIMITS,
    ) -> OpenFace:
        scope = TenantScope(self._pool.raw_pool, TenantContext(space, user))

        async def selection() -> Selection | None:
            async with scope.begin() as work:
                row = await work.connection.fetchrow(
                    """SELECT b.avatar->>'talking_avatar_id' AS talking,
                              b.avatar->>'simli_face_id' AS simli,k.id,k.kind,k.xmin::text AS revision
                         FROM threads t JOIN bots b ON b.id=t.bot_id AND b.status='active'
                         JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$3
                         JOIN secrets k ON k.space_id=b.space_id AND k.audience_user_id=$4
                          AND k.kind=CASE WHEN b.avatar->>'talking_avatar_id' IS NOT NULL
                            THEN 'talking_avatar_key' ELSE 'simli_key' END
                        WHERE t.id=$1 AND t.bot_id=$2 AND t.archived_at IS NULL""",
                    thread,
                    bot,
                    user,
                    UUID(int=0),
                )
                if not row or not (face := row["talking"] or row["simli"]):
                    return None
                return Selection(row["kind"], face, row["id"], row["revision"])

        @asynccontextmanager
        async def connect() -> AsyncIterator[Face]:
            if (
                not self._peer
                or not self._policy.enabled("AllowLiveAvatars")
                or self._slot.locked()
            ):
                raise ValueError("Live avatar unavailable")
            async with self._slot:
                selected = await selection()
                if selected is None:
                    raise ValueError("No live face selected")
                async with scope.begin() as work:
                    key = await self._vault.reveal(work, space, selected.key, selected.provider)

                valid_until = 0.0
                check = asyncio.Lock()

                async def access() -> bool:
                    nonlocal valid_until
                    async with check:
                        now = asyncio.get_running_loop().time()
                        if now < valid_until:
                            return True
                        if await selection() != selected:
                            return False
                        valid_until = now + 1
                        return True

                provider = (
                    SimliSignalingProvider()
                    if selected.provider == "simli_key"
                    else TalkingAvatarSignalingProvider()
                )
                async with asyncio.timeout(30):
                    session = await provider.open(key, selected.face, self._peer(limits), access)
                async with session:
                    yield ConnectedFace(session)

        return connect
