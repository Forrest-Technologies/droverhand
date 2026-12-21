"""Bound the driver picture before handing it to a remote model."""

from drover.desktop_screen.constants import MAX_PICTURE_BYTES, MAX_PICTURE_SIDE
from drover.desktop_screen.models import ScreenCapture
from drover.desktop_screen.picture_format import JPEG_MEDIA_TYPE, PNG_MEDIA_TYPE
from drover.files.screen_images import encode_screen


def as_png(picture: bytes, side: int) -> ScreenCapture | None:
    return _encode(picture, side, None)


def as_jpeg(picture: bytes, side: int, quality: int) -> ScreenCapture | None:
    if not 1 <= quality <= 100:
        return None
    return _encode(picture, side, quality)


def _encode(picture: bytes, side: int, quality: int | None) -> ScreenCapture | None:
    if not 1 <= side <= MAX_PICTURE_SIDE:
        return None
    result = encode_screen(picture, side, quality, MAX_PICTURE_BYTES)
    if result is None:
        return None
    return ScreenCapture(*result, media_type=PNG_MEDIA_TYPE if quality is None else JPEG_MEDIA_TYPE)
