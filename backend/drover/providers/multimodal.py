"""Validate bounded inline images before provider request shaping."""

import base64
import binascii
from dataclasses import dataclass, field

from drover.files.inspection import image_size
from drover.files.model_images import MAX_PROVIDER_IMAGE_BYTES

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


def inline_image(
    content_type: str,
    uri: str | None,
    media_type_value: str | None,
) -> InlineImage | None:
    if content_type not in {"data", "uri"}:
        return None
    if content_type != "data" or not isinstance(uri, str):
        raise ModelInputError("Provider requests accept inline images only.")
    media_type = media_type_value.lower() if isinstance(media_type_value, str) else ""
    if media_type not in _SUPPORTED:
        raise ModelInputError("Provider requests accept supported image data only.")
    prefix = f"data:{media_type};base64,"
    if uri[: len(prefix)].lower() != prefix:
        raise ModelInputError("Inline image data is malformed.")
    encoded = uri[len(prefix) :]
    if len(encoded) > ((MAX_PROVIDER_IMAGE_BYTES + 2) // 3) * 4:
        raise ModelInputError("Inline image exceeds its size limit.")
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ModelInputError("Inline image data is malformed.") from None
    if not decoded or len(decoded) > MAX_PROVIDER_IMAGE_BYTES:
        raise ModelInputError("Inline image exceeds its size limit.")
    facts = image_size(decoded)
    if facts is None or facts[0] != media_type:
        raise ModelInputError("Inline image data does not match its media type.")
    return InlineImage(media_type, encoded)


# AnthropicLimits.MaxPdfBytes: base64 of a PDF this size fills the provider's largest request (128 MB).
MAX_PROVIDER_PDF_BYTES = 128 * 1024 * 1024 // 4 * 3


def inline_pdf(content_type: str, uri: str | None, media_type_value: str | None) -> str | None:
    """A PDF held inline, as its base64 for a document block; None for anything that is not one."""
    media_type = media_type_value.lower() if isinstance(media_type_value, str) else ""
    if content_type != "data" or media_type != "application/pdf":
        return None
    prefix = "data:application/pdf;base64,"
    if not isinstance(uri, str) or uri[: len(prefix)].lower() != prefix:
        raise ModelInputError("Inline PDF data is malformed.")
    encoded = uri[len(prefix) :]
    if len(encoded) > ((MAX_PROVIDER_PDF_BYTES + 2) // 3) * 4:
        raise ModelInputError("Inline PDF exceeds its size limit.")
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ModelInputError("Inline PDF data is malformed.") from None
    if not decoded.startswith(b"%PDF-"):
        raise ModelInputError("Inline PDF data does not match its media type.")
    return encoded
