"""The one place the connector checks the server address it keeps."""

from __future__ import annotations

import ipaddress
from typing import Final
from urllib.parse import urlsplit

NOT_SECURE_SENTENCE: Final = (
    "The server address must start with https://. "
    "Plain http:// works only for a server on this computer."
)
NOT_AN_ADDRESS_SENTENCE: Final = (
    "That is not a server address. It looks like https://drover.example."
)


def check_origin(address: str) -> tuple[str | None, str | None]:
    """The origin as the connector keeps it, or the sentence that says why it cannot be used."""
    text = address.strip()
    if not text or any(character.isspace() for character in text):
        return None, NOT_AN_ADDRESS_SENTENCE
    try:
        parsed = urlsplit(text)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None, NOT_AN_ADDRESS_SENTENCE
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None, NOT_AN_ADDRESS_SENTENCE
    if parsed.scheme == "http" and not _is_loopback(host):
        return None, NOT_SECURE_SENTENCE
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority = f"{authority}:{port}"
    return f"{parsed.scheme}://{authority}", None


def origin_host(origin: str) -> str:
    """The host name shown in the connector's one-line terminal messages."""
    return urlsplit(origin).hostname or origin


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
