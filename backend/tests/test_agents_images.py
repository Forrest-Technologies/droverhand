"""Bounded user attachment hydration for model calls."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from PIL import Image

from drover.agents.history import (
    CanonicalMessage,
    ImagePart,
    _parts_json,
    to_framework_messages,
)
from drover.agents.images import _hydrate
from drover.files.service import StoredFile
from drover.files.settings import FileSettings


class _Files:
    def __init__(self, stored: StoredFile | None, content: bytes | None) -> None:
        self.stored = stored
        self.content = content
        self.reads = 0

    async def find(self, file: UUID, project: UUID | None = None) -> StoredFile | None:
        del project
        return self.stored if self.stored and self.stored.id == file else None

    async def read_bounded(self, file: StoredFile, limit: int) -> bytes | None:
        self.reads += 1
        if self.content is None or file.size > limit or len(self.content) > limit:
            return None
        return self.content


async def test_hydration_requires_exact_visible_user_message_ownership(tmp_path: Path) -> None:
    thread, message, file = uuid4(), uuid4(), uuid4()
    content = _png(4, 3)
    stored = _stored(file, thread, uuid4(), content)
    files = _Files(stored, content)
    original = CanonicalMessage(
        "user",
        [ImagePart(file, "caller-name.png", "image/png", len(content), 4, 3)],
        str(message),
    )

    [answer] = await _hydrate([original], files, thread, FileSettings(tmp_path))

    assert isinstance(answer.parts[0], ImagePart)
    assert answer.parts[0].data is None
    assert files.reads == 0


async def test_hydration_fits_image_and_keeps_bytes_out_of_canonical_storage(
    tmp_path: Path,
) -> None:
    thread, message, file = uuid4(), uuid4(), uuid4()
    content = _png(2_000, 10)
    stored = _stored(file, thread, message, content)
    original = CanonicalMessage(
        "user",
        [ImagePart(file, "untrusted.png", "image/png", len(content), 2_000, 10)],
        str(message),
    )

    [answer] = await _hydrate(
        [original],
        _Files(stored, content),
        thread,
        FileSettings(tmp_path, max_file_bytes=len(content) + 1),
    )

    part = answer.parts[0]
    assert isinstance(part, ImagePart)
    assert part.data is not None
    assert part.name == "stored.png"
    assert part.width == 1_568
    assert "data=" not in repr(part)
    assert _parts_json(answer.parts, uuid4()) == []
    framework = to_framework_messages([answer])[0]
    assert [content.type for content in framework.contents] == ["text", "data"]
    uri = framework.contents[1].uri
    assert uri is not None and uri.startswith("data:image/jpeg;base64,")


async def test_hydration_refuses_spoofed_media_and_oversized_files(tmp_path: Path) -> None:
    thread, message, file = uuid4(), uuid4(), uuid4()
    content = b"not an image"
    stored = _stored(file, thread, message, content, content_type="image/png")
    files = _Files(stored, content)
    original = CanonicalMessage("user", [ImagePart(file, "bad.png")], str(message))

    [answer] = await _hydrate(
        [original],
        files,
        thread,
        FileSettings(tmp_path, max_file_bytes=len(content) + 1),
    )

    assert isinstance(answer.parts[0], ImagePart)
    assert answer.parts[0].data is None
    assert files.reads == 1


def _stored(
    file: UUID,
    thread: UUID,
    message: UUID,
    content: bytes,
    *,
    content_type: str = "image/png",
) -> StoredFile:
    return StoredFile(
        file,
        uuid4(),
        UUID(int=0),
        "safe-key",
        thread,
        None,
        None,
        message,
        "stored.png",
        content_type,
        len(content),
        "0" * 64,
        uuid4(),
        None,
        2_000,
        10,
        None,
        None,
        datetime.now(UTC),
    )


def _png(width: int, height: int) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), "blue").save(output, "PNG")
    return output.getvalue()
