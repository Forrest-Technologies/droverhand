"""Validate bounded inline images before provider request shaping."""

import base64
import binascii
from dataclasses import dataclass, field

from agent_framework import Content

from drover.files.inspection import image_size

_MAX_IMAGE_BYTES = 3_750_000
_SUPPORTED = {"image/gif", "image/jpeg", "image/png", "image/webp"}


class ModelInputError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class InlineImage:
    media_type: str
    encoded: str = field(repr=False)

    @property
    def data_uri(self) -> str:
        return f"data:{self.media_type};base64,{self.encoded}"


def inline_image(content: Content) -> InlineImage | None:
    if content.type not in {"data", "uri"}:
        return None
    if content.type != "data" or not isinstance(content.uri, str):
        raise ModelInputError("Provider requests accept inline images only.")
    media_type = content.media_type.lower() if isinstance(content.media_type, str) else ""
    if media_type not in _SUPPORTED:
        raise ModelInputError("Provider requests accept supported image data only.")
    prefix = f"data:{media_type};base64,"
    if not content.uri.lower().startswith(prefix):
        raise ModelInputError("Inline image data is malformed.")
    encoded = content.uri[len(prefix) :]
    if len(encoded) > ((_MAX_IMAGE_BYTES + 2) // 3) * 4:
        raise ModelInputError("Inline image exceeds its size limit.")
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ModelInputError("Inline image data is malformed.") from None
    if not decoded or len(decoded) > _MAX_IMAGE_BYTES:
        raise ModelInputError("Inline image exceeds its size limit.")
    facts = image_size(decoded)
    if facts is None or facts[0] != media_type:
        raise ModelInputError("Inline image data does not match its media type.")
    return InlineImage(media_type, encoded)
