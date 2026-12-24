"""What a worker process remembers of the attachments its runs have read.

Every run of a conversation shows the model the same attachments again. Reading a PDF takes a
parser process and about 0.2 s, and fitting a phone's photograph up to 0.1 s, once for each file of
each run. The answer depends on nothing but the file's bytes and the limits it was read with.
"""

import asyncio
import hashlib
from collections import OrderedDict
from collections.abc import Hashable
from pathlib import Path
from uuid import UUID

from drover.files.model_images import fit_image
from drover.files.reading import Reading, extract

type Fitted = tuple[bytes, str, int, int]

_LIMIT = 64 << 20
# What an entry costs beside its text and pictures, so that small ones are bounded too.
_ENTRY = 1 << 10


class PreparedFiles:
    """Extracted documents and fitted pictures, kept in memory by their content's SHA-256.

    The caller has read the file's row in its own tenant scope before it asks, on every run: this
    holds no access decision. The digest is taken of the stored bytes on every call and never from
    the row. The space is part of the key, so one space is never answered from another's file and
    cannot tell from the time an answer takes that another space has the same one.

    The kept text and pictures take at most ``limit`` bytes together, and the least recently used go
    first. A file that is deleted is no longer asked for, but what was kept of it stays in memory
    until it gives way or the process ends. A file that could not be read is not remembered, since
    a full machine or a deadline looks the same as a damaged file. Two runs that meet a new file at
    the same moment both read it.
    """

    def __init__(self, limit: int = _LIMIT) -> None:
        self._limit = limit
        self._kept: OrderedDict[Hashable, tuple[object, int]] = OrderedDict()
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
        """``extract``, or what it answered for the same bytes and limits."""
        try:
            # Read in pieces, before the wait for a parser: a file that is known needs neither.
            # A stored file is never rewritten, so these are the bytes ``extract`` then reads.
            digest = await asyncio.to_thread(_digest, path)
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

    def _find(self, key: Hashable) -> object:
        found = self._kept.get(key)
        if found is None:
            return None
        self._kept.move_to_end(key)
        return found[0]

    def _keep(self, key: Hashable, value: object, size: int) -> None:
        replaced = self._kept.pop(key, None)
        if replaced is not None:
            self.size -= replaced[1]
        size += _ENTRY
        self._kept[key] = (value, size)
        self.size += size
        while self.size > self._limit:
            _, (_, freed) = self._kept.popitem(last=False)
            self.size -= freed


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()
