from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from uuid import UUID

MAX_PICTURE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
PREVIEW_SECONDS = 10 * 60


@dataclass(frozen=True, slots=True)
class _Picture:
    content: bytes
    expires: float
    job: UUID | None


class ScreenPreviews:
    """Bounded, process-local screen previews keyed by full tenant identity."""

    def __init__(self) -> None:
        self._pictures: OrderedDict[tuple[UUID, UUID, UUID], _Picture] = OrderedDict()
        self._bytes = 0

    def keep(
        self,
        space_id: UUID,
        user_id: UUID,
        call_id: UUID,
        content: bytes,
        *,
        job: UUID | None = None,
    ) -> bool:
        if not content or len(content) > MAX_PICTURE_BYTES:
            return False
        self._expire()
        key = (space_id, user_id, call_id)
        previous = self._pictures.pop(key, None)
        if previous is not None:
            self._bytes -= len(previous.content)
        while self._pictures and self._bytes + len(content) > MAX_TOTAL_BYTES:
            _, evicted = self._pictures.popitem(last=False)
            self._bytes -= len(evicted.content)
        if self._bytes + len(content) > MAX_TOTAL_BYTES:
            return False
        self._pictures[key] = _Picture(content, monotonic() + PREVIEW_SECONDS, job)
        self._bytes += len(content)
        return True

    def read(
        self, space_id: UUID, user_id: UUID, call_id: UUID, *, job: UUID | None = None
    ) -> bytes | None:
        self._expire()
        key = (space_id, user_id, call_id)
        picture = self._pictures.get(key)
        if picture is None or (job is not None and job != picture.job):
            return None
        self._pictures.move_to_end(key)
        return picture.content

    def _expire(self) -> None:
        now = monotonic()
        expired = [key for key, picture in self._pictures.items() if picture.expires <= now]
        for key in expired:
            picture = self._pictures.pop(key)
            self._bytes -= len(picture.content)
