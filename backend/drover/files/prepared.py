"""What a worker process remembers of the attachments its runs have read.

Every run of a conversation shows the model the same attachments again. Reading a PDF takes a
parser process and about 0.2 s, and fitting a phone's photograph up to 0.1 s, once for each file of
each run. The answer depends on nothing but the file's bytes and the limits it was read with.
"""

import asyncio
import hashlib
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from pathlib import Path
from uuid import UUID
from weakref import ref

from drover.files import reading as documents
from drover.files.model_images import fit_image
from drover.files.reading import Reading, extract

type Fitted = tuple[bytes, str, int, int]

_LIMIT = 64 << 20
# What an entry costs beside its text and pictures, so that small ones are bounded too.
_ENTRY = 1 << 10
_UNUSED_SECONDS = 60 * 60


class PreparedFiles:
    """Extracted documents and fitted pictures, kept in memory by their content's SHA-256.

    The caller has read the file's row in its own tenant scope before it asks, on every run: this
    holds no access decision. The digest is taken of the stored bytes on every call and never from
    the row. The space is part of the key, so one space is never answered from another's file and
    cannot tell from the time an answer takes that another space has the same one.

    The kept text and pictures take at most ``limit`` bytes together, and the least recently used go
    first. What was not used for an hour goes too, also when nothing else is asked for. A file that
    is deleted is no longer asked for, so what was kept of it is gone an hour after its last use at
    the latest. A file that could not be read is not remembered, since
    a full machine or a deadline looks the same as a damaged file. Two runs that meet a new file at
    the same moment both read it.
    """

    def __init__(self, limit: int = _LIMIT, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        # Each entry's value, size and last use, the least recently used first.
        self._kept: OrderedDict[Hashable, tuple[object, int, float]] = OrderedDict()
        self._timer: asyncio.TimerHandle | None = None
        self.size = 0

    async def document(
        self,
        space: UUID,
        path: Path,
        media_type: str,
        max_bytes: int,
        pages: int,
        *,
        max_images: int = 0,
    ) -> Reading:
        """``extract``, or what it answered for the same bytes and limits. Storage that does not
        answer within ``extract``'s own limit is not waited for again: the file is unreadable."""
        try:
            # Read in pieces, before the wait for a parser: a file that is known needs neither.
            # A stored file is never rewritten, so these are the bytes ``extract`` then reads.
            async with asyncio.timeout(documents._READ_SECONDS):
                digest = await asyncio.to_thread(_digest, path)
        except TimeoutError:
            return Reading(reason=documents._DAMAGED)
        except OSError:
            return await extract(path, media_type, max_bytes, pages, max_images=max_images)
        key = (space, digest, media_type, max_bytes, pages, max_images)
        known = self._find(key)
        if isinstance(known, Reading):
            return known
        reading = await extract(path, media_type, max_bytes, pages, max_images=max_images)
        if reading.reason is None:
            pictures = sum(len(data) for data, _, _ in reading.pictures)
            self._keep(key, reading, reading.text.__sizeof__() + pictures)
        return reading

    async def picture(self, space: UUID, content: bytes) -> Fitted | None:
        """``fit_image``, or what it answered for the same bytes."""
        digest = await asyncio.to_thread(lambda: hashlib.sha256(content).digest())
        key = (space, digest)
        known = self._find(key)
        if isinstance(known, tuple):
            data, media_type, width, height = known
            return content if data is None else data, media_type, width, height
        fitted = await fit_image(content)
        if fitted is not None:
            data, media_type, width, height = fitted
            # A picture that is sent as it is needs no second copy.
            changed = None if data is content else data
            self._keep(key, (changed, media_type, width, height), len(changed or b""))
        return fitted

    def forget_unused(self) -> None:
        """Drop what was not used for an hour. It looks at the oldest entry, and at no more than it
        drops."""
        while self._kept:
            _, size, used = next(iter(self._kept.values()))
            if self._clock() - used < _UNUSED_SECONDS:
                return
            self._kept.popitem(last=False)
            self.size -= size

    def _forget_later(self) -> None:
        """One timer, for the oldest entry. It does not keep this object alive."""
        if self._timer is None and self._kept:
            _, _, used = next(iter(self._kept.values()))
            wait = max(0.0, used + _UNUSED_SECONDS - self._clock())
            self._timer = asyncio.get_running_loop().call_later(wait, _wake, ref(self))

    def _find(self, key: Hashable) -> object:
        self.forget_unused()
        found = self._kept.get(key)
        if found is None:
            return None
        value, size, _ = found
        self._kept[key] = (value, size, self._clock())
        self._kept.move_to_end(key)
        return value

    def _keep(self, key: Hashable, value: object, size: int) -> None:
        replaced = self._kept.pop(key, None)
        if replaced is not None:
            self.size -= replaced[1]
        size += _ENTRY
        self._kept[key] = (value, size, self._clock())
        self.size += size
        while self.size > self._limit:
            _, (_, freed, _) = self._kept.popitem(last=False)
            self.size -= freed
        self._forget_later()


def _wake(files: ref[PreparedFiles]) -> None:
    kept = files()
    if kept is not None:
        kept._timer = None
        kept.forget_unused()
        kept._forget_later()


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()
