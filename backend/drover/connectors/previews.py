from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from uuid import UUID

MAX_PICTURE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
# The pictures for the conversation are small and many. They have room of their own, so that they
# never push out a picture that a bot asked for.
MAX_SHOWN_BYTES = 32 * 1024 * 1024
MAX_PICTURES = 1024
PREVIEW_SECONDS = 10 * 60

type _Key = tuple[UUID, UUID, UUID]


@dataclass(frozen=True, slots=True)
class _Picture:
    content: bytes
    expires: float
    job: UUID | None


class _Shelf:
    """Pictures within a number of bytes. The ones that nobody looked at for longest go first."""

    def __init__(self, room: int) -> None:
        self._room = room
        self._pictures: OrderedDict[_Key, _Picture] = OrderedDict()
        self._bytes = 0

    def keep(self, key: _Key, picture: _Picture) -> bool:
        self.drop(key)
        if len(picture.content) > self._room:
            return False
        while self._pictures and (
            self._bytes + len(picture.content) > self._room or len(self._pictures) >= MAX_PICTURES
        ):
            self.drop(next(iter(self._pictures)))
        self._pictures[key] = picture
        self._bytes += len(picture.content)
        return True

    def read(self, key: _Key) -> _Picture | None:
        picture = self._pictures.get(key)
        if picture is not None:
            self._pictures.move_to_end(key)
        return picture

    def expire(self) -> None:
        now = monotonic()
        for key in [key for key, picture in self._pictures.items() if picture.expires <= now]:
            self.drop(key)

    def next_expiry(self) -> float | None:
        return min((picture.expires for picture in self._pictures.values()), default=None)

    def drop(self, key: _Key) -> None:
        picture = self._pictures.pop(key, None)
        if picture is not None:
            self._bytes -= len(picture.content)


class ScreenPreviews:
    """Bounded, process-local screen previews keyed by full tenant identity.

    A call can have two: the picture that its bot asked for, and the one that only the person
    sees in the conversation (``shown``), which has the bot's pointer and marks in it.
    """

    def __init__(self) -> None:
        self._asked = _Shelf(MAX_TOTAL_BYTES)
        self._shown = _Shelf(MAX_SHOWN_BYTES)
        self._timer: asyncio.TimerHandle | None = None

    def keep(
        self,
        space_id: UUID,
        user_id: UUID,
        call_id: UUID,
        content: bytes,
        *,
        job: UUID | None = None,
        shown: bool = False,
    ) -> bool:
        if not content or len(content) > MAX_PICTURE_BYTES:
            return False
        self._expire()
        kept = (self._shown if shown else self._asked).keep(
            (space_id, user_id, call_id), _Picture(content, monotonic() + PREVIEW_SECONDS, job)
        )
        self._watch()
        return kept

    def read(
        self,
        space_id: UUID,
        user_id: UUID,
        call_id: UUID,
        *,
        job: UUID | None = None,
        shown: bool = False,
    ) -> bytes | None:
        self._expire()
        picture = (self._shown if shown else self._asked).read((space_id, user_id, call_id))
        if picture is None or (job is not None and job != picture.job):
            return None
        return picture.content

    def forget_shown(self, space_id: UUID, user_id: UUID, call_id: UUID) -> None:
        self._shown.drop((space_id, user_id, call_id))

    def _expire(self) -> None:
        self._asked.expire()
        self._shown.expire()

    def _watch(self) -> None:
        """Forgets a picture when its time is over, also when nobody asks for one again."""
        if self._timer is not None:
            return
        ends = [end for shelf in (self._asked, self._shown) if (end := shelf.next_expiry())]
        if not ends:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timer = loop.call_later(max(0.0, min(ends) - monotonic()) + 0.01, self._lapse)

    def _lapse(self) -> None:
        self._timer = None
        self._expire()
        self._watch()
