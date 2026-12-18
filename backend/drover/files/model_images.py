"""Bound and resize stored pictures for multimodal model input."""

import warnings
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PROVIDER_IMAGE_BYTES = 3_750_000
_MAX_DECODED_BYTES = 64 * 1024 * 1024
_MAX_SOURCE_PIXELS = _MAX_DECODED_BYTES // 4
_MAX_EDGE = 1_568
_JPEG_QUALITY = 85
_MEDIA_TYPES = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


# Rust candidate: move bounded decode, orientation, resize, and encode here if profiling shows CPU pressure.
def fit_for_model(content: bytes) -> tuple[bytes, str, int, int] | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as probe:
                media_type = _MEDIA_TYPES.get(probe.format or "")
                width, height = probe.size
                frames = getattr(probe, "n_frames", 1)
                if (
                    media_type is None
                    or width <= 0
                    or height <= 0
                    or width * height > _MAX_SOURCE_PIXELS
                ):
                    return None
                probe.verify()
            if (
                frames > 1
                and len(content) <= MAX_PROVIDER_IMAGE_BYTES
                and max(width, height) <= _MAX_EDGE
            ):
                return content, media_type, width, height
            with Image.open(BytesIO(content)) as opened:
                if frames > 1:
                    return None
                source: Image.Image = ImageOps.exif_transpose(opened)
                try:
                    width, height = source.size
                    if max(width, height) <= _MAX_EDGE and len(content) <= MAX_PROVIDER_IMAGE_BYTES:
                        source.load()
                        return content, media_type, width, height
                    source.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
                    width, height = source.size
                    output = BytesIO()
                    if "A" in source.getbands():
                        source.save(output, format="PNG", optimize=True)
                        media_type = "image/png"
                    else:
                        if source.mode != "RGB":
                            converted = source.convert("RGB")
                            source.close()
                            source = converted
                        source.save(output, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
                        media_type = "image/jpeg"
                    fitted = output.getvalue()
                    if len(fitted) > MAX_PROVIDER_IMAGE_BYTES:
                        return None
                    return fitted, media_type, width, height
                finally:
                    source.close()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ):
        return None
