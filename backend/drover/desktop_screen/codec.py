"""Bound the driver picture before handing it to a remote model."""

from io import BytesIO

from PIL import Image

from drover.desktop_screen.constants import MAX_PICTURE_BYTES, MAX_PICTURE_SIDE
from drover.desktop_screen.models import ScreenCapture
from drover.desktop_screen.picture_format import JPEG_MEDIA_TYPE, PNG_MEDIA_TYPE


def as_png(picture: bytes, side: int) -> ScreenCapture | None:
    return _encode(picture, side, None)


def as_jpeg(picture: bytes, side: int, quality: int) -> ScreenCapture | None:
    if not 1 <= quality <= 100:
        return None
    return _encode(picture, side, quality)


def _encode(picture: bytes, side: int, quality: int | None) -> ScreenCapture | None:
    if not 1 <= side <= MAX_PICTURE_SIDE:
        return None
    try:
        with Image.open(BytesIO(picture), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
                return None
            image.thumbnail((side, side), Image.Resampling.LANCZOS)
            with image.convert("RGB") as frame:
                frame.info.clear()
                output = BytesIO()
                if quality is None:
                    frame.save(output, format="PNG")
                else:
                    frame.save(output, format="JPEG", quality=quality)
                if output.tell() > MAX_PICTURE_BYTES:
                    return None
                return ScreenCapture(
                    output.getvalue(),
                    frame.width,
                    frame.height,
                    media_type=PNG_MEDIA_TYPE if quality is None else JPEG_MEDIA_TYPE,
                )
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
