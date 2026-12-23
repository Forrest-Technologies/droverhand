"""Bounded content inspection independent of caller-supplied media types."""

import codecs
import re
from dataclasses import dataclass
from pathlib import PurePath

# How much of a stored file is kept for `inspect`.
HEAD_BYTES = 256 * 1024
_TEXT_TYPES = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".xml": "application/xml",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".html": "text/html",
    ".htm": "text/html",
    ".mmd": "text/vnd.mermaid",
    ".mermaid": "text/vnd.mermaid",
}
_OFFICE_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
_OTHER_TYPES = {
    ".zip": "application/zip",
    ".gz": "application/gzip",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
}
_FORBIDDEN_NAME = re.compile(r"[\x00-\x1f\x7f<>:\"|?*]")


@dataclass(frozen=True, slots=True)
class FileFacts:
    kind: str
    content_type: str
    width: int | None = None
    height: int | None = None
    preview: str | None = None


def clean_name(value: str | None) -> str:
    name = (value or "").replace("\\", "/").rsplit("/", 1)[-1]
    clean = _FORBIDDEN_NAME.sub("", name).strip().strip(".")
    return clean[-200:] if clean else "file"


def inspect(head: bytes, name: str) -> FileFacts:
    image = image_size(head)
    if image is not None:
        media, width, height = image
        if width <= 30_000 and height <= 30_000:
            return FileFacts("image", media, width, height)
    suffix = PurePath(name).suffix.lower()
    if head.startswith(b"%PDF-"):
        return FileFacts("document", "application/pdf")
    if head.startswith(b"PK\x03\x04") and suffix in _OFFICE_TYPES:
        return FileFacts("document", _OFFICE_TYPES[suffix])
    if b"\x00" not in head:
        try:
            # The head of a longer file can end inside a character, which is no damage.
            text = codecs.getincrementaldecoder("utf-8")().decode(head, len(head) < HEAD_BYTES)
        except UnicodeDecodeError:
            pass
        else:
            preview = "\n".join(text.replace("\r\n", "\n").replace("\r", "\n").split("\n")[:6])
            return FileFacts(
                "text", _TEXT_TYPES.get(suffix, "text/plain"), preview=preview[:500].rstrip()
            )
    return FileFacts("other", _OTHER_TYPES.get(suffix, "application/octet-stream"))


def image_size(content: bytes) -> tuple[str, int, int] | None:
    if (
        len(content) >= 24
        and content.startswith(b"\x89PNG\r\n\x1a\n")
        and content[12:16] == b"IHDR"
    ):
        return (
            "image/png",
            int.from_bytes(content[16:20], "big"),
            int.from_bytes(content[20:24], "big"),
        )
    if len(content) >= 10 and content[:6] in {b"GIF87a", b"GIF89a"}:
        return (
            "image/gif",
            int.from_bytes(content[6:8], "little"),
            int.from_bytes(content[8:10], "little"),
        )
    if len(content) >= 30 and content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        chunk = content[12:16]
        if chunk == b"VP8X":
            return (
                "image/webp",
                1 + int.from_bytes(content[24:27], "little"),
                1 + int.from_bytes(content[27:30], "little"),
            )
        if chunk == b"VP8L" and content[20] == 0x2F:
            bits = int.from_bytes(content[21:25], "little")
            return "image/webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if content.startswith(b"\xff\xd8\xff"):
        jpeg = _jpeg_size(content)
        if jpeg is not None:
            return "image/jpeg", *jpeg
    return None


def _jpeg_size(content: bytes) -> tuple[int, int] | None:
    offset = 2
    while offset + 4 <= len(content):
        if content[offset] != 0xFF:
            return None
        marker = content[offset + 1]
        offset += 2
        if marker in {0xD8, 0xD9}:
            continue
        if marker == 0xDA:
            return None
        length = int.from_bytes(content[offset : offset + 2], "big")
        if length < 2 or offset + length > len(content):
            return None
        if (
            marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
            and length >= 7
        ):
            return int.from_bytes(content[offset + 5 : offset + 7], "big"), int.from_bytes(
                content[offset + 3 : offset + 5], "big"
            )
        offset += length
    return None
