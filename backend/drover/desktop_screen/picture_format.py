"""PNG and JPEG identification and size from their own bytes.

Port of Drover.Contracts/Connectors/PictureFormat.cs.
"""

from __future__ import annotations

from typing import Final

PNG_MEDIA_TYPE: Final = "image/png"
JPEG_MEDIA_TYPE: Final = "image/jpeg"
MAX_JPEG_HEADER_BYTES: Final = 256 * 1024

_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_JPEG_START: Final = b"\xff\xd8\xff"


def media_type(data: bytes) -> str | None:
    if data.startswith(_PNG_SIGNATURE):
        return PNG_MEDIA_TYPE
    if data.startswith(_JPEG_START):
        return JPEG_MEDIA_TYPE
    return None


def picture_size(data: bytes) -> tuple[int, int] | None:
    kind = media_type(data)
    if kind == PNG_MEDIA_TYPE:
        return _png_size(data)
    if kind == JPEG_MEDIA_TYPE:
        return _jpeg_size(data)
    return None


def png_size(data: bytes) -> tuple[int, int]:
    """The size in the IHDR chunk, or (0, 0) for bytes that are not a PNG header."""
    if len(data) < 24 or data[12:16] != b"IHDR":
        return 0, 0
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _png_size(data: bytes) -> tuple[int, int] | None:
    width, height = png_size(data)
    return (width, height) if width >= 1 and height >= 1 else None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    end = min(len(data), MAX_JPEG_HEADER_BYTES)
    at = 2
    while at + 4 <= end:
        if data[at] != 0xFF:
            return None
        marker = data[at + 1]
        if marker == 0xFF:
            at += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            at += 2
            continue
        if marker in (0xD9, 0xDA):
            return None
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        if length < 2:
            return None
        if _is_frame_header(marker):
            if at + 9 > end:
                return None
            height = int.from_bytes(data[at + 5 : at + 7], "big")
            width = int.from_bytes(data[at + 7 : at + 9], "big")
            return (width, height) if width >= 1 and height >= 1 else None
        at += 2 + length
    return None


def _is_frame_header(marker: int) -> bool:
    return 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC)
