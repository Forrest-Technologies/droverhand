"""Resize a single screen image without retaining metadata."""

from io import BytesIO

from PIL import Image


def encode_screen(
    picture: bytes, side: int, quality: int | None, max_bytes: int
) -> tuple[bytes, int, int] | None:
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
                if output.tell() > max_bytes:
                    return None
                return output.getvalue(), frame.width, frame.height
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
