"""Wire format for a live sandbox screen. Pixels stay in binary frames and are never logged."""

from __future__ import annotations

import json
import struct
from typing import Any

from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.desktop import SCREEN_HEIGHT, SCREEN_WIDTH
from drover.sandboxes.protocol import Picture

FRAME = 0x02
_MAX_TEXT = 8 * 1024
_MAX_FRAME = 16 * 1024 * 1024
_INPUT_KEYS = frozenset(
    {"kind", "x", "y", "button", "twice", "text", "keys", "direction", "amount", "x2", "y2"}
)


class ScreenWireError(ValueError):
    """A client message the stream refuses. The sentence is safe to send back."""


def encode_frame(picture: Picture) -> bytes:
    if not 1 <= picture.width <= 8192 or not 1 <= picture.height <= 8192:
        raise ScreenWireError("The sandbox returned an invalid screen image.")
    if len(picture.png) > _MAX_FRAME:
        raise ScreenWireError("The sandbox returned an invalid screen image.")
    return bytes([FRAME]) + struct.pack(">HH", picture.width, picture.height) + picture.png


def decode_frame(payload: bytes) -> tuple[int, int, bytes]:
    if len(payload) < 6 or payload[0] != FRAME:
        raise ScreenWireError("The screen frame could not be read.")
    width, height = struct.unpack(">HH", payload[1:5])
    png = payload[5:]
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ScreenWireError("The screen frame could not be read.")
    return width, height, png


def encode_text(message: dict[str, object]) -> str:
    return json.dumps(message, separators=(",", ":"))


def decode_text(raw: str) -> dict[str, Any]:
    if len(raw) > _MAX_TEXT:
        raise ScreenWireError("That screen message is too large.")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ScreenWireError("That screen message could not be read.") from error
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        raise ScreenWireError("That screen message could not be read.")
    return value


def input_of(message: dict[str, Any]) -> SandboxInput:
    body = {key: message[key] for key in _INPUT_KEYS if key in message}
    try:
        parsed = SandboxInput.model_validate(body)
    except Exception as error:
        raise ScreenWireError("Choose a supported screen action.") from error
    if parsed.kind == "type" and parsed.text:
        # Typed text is never copied into a refusal.
        pass
    if parsed.x is not None and not 0 <= parsed.x < SCREEN_WIDTH:
        raise ScreenWireError("Choose a point on the screen.")
    if parsed.y is not None and not 0 <= parsed.y < SCREEN_HEIGHT:
        raise ScreenWireError("Choose a point on the screen.")
    return parsed
