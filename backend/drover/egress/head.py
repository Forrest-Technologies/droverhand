"""Bounded HTTP proxy request-head parsing and sanitizing."""

from __future__ import annotations

import base64
import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

MAX_HEAD_BYTES = 64 * 1024
_METHOD = re.compile(r"^[A-Za-z]+$")
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_HOST = re.compile(r"^[A-Za-z0-9._-]{1,253}$")
_HOP = frozenset(
    {
        "proxy-authorization",
        "proxy-connection",
        "proxy-authenticate",
        "connection",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_MAX_BODY_BYTES = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class ProxyRequestHead:
    method: str
    target: str
    version: str
    headers: tuple[tuple[str, str], ...]

    @classmethod
    def parse(cls, value: bytes) -> ProxyRequestHead | None:
        if len(value) > MAX_HEAD_BYTES or b"\0" in value:
            return None
        try:
            text = value.decode("ascii")
        except UnicodeDecodeError:
            return None
        lines = text.split("\r\n")
        first = lines[0].split(" ") if lines else []
        if (
            len(first) != 3
            or not _METHOD.fullmatch(first[0])
            or not first[1]
            or first[2] not in ("HTTP/1.0", "HTTP/1.1")
        ):
            return None
        headers: list[tuple[str, str]] = []
        for line in lines[1:]:
            name, separator, raw = line.partition(":")
            if (
                not separator
                or not _HEADER_NAME.fullmatch(name.strip())
                or any(ord(character) < 32 and character != "\t" for character in raw)
                or any(ord(character) == 127 for character in raw)
            ):
                return None
            headers.append((name.strip(), raw.strip()))
        return cls(first[0], first[1], first[2], tuple(headers))

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        return next((value for key, value in self.headers if key.lower() == lowered), None)

    def credentials(self) -> tuple[UUID, str] | None:
        header = self.header("proxy-authorization")
        if (
            header is None
            or sum(name.lower() == "proxy-authorization" for name, _ in self.headers) != 1
            or header[:6].lower() != "basic "
        ):
            return None
        try:
            decoded = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return None
        user, separator, token = decoded.partition(":")
        if not separator or not user.startswith("sbx-") or not token:
            return None
        try:
            return UUID(user[4:]), token
        except ValueError:
            return None

    def destination(self) -> tuple[str, int] | None:
        if self.method.upper() == "CONNECT":
            parsed = urlsplit(f"tcp://{self.target}")
            if (
                ":" not in self.target
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in ("", "/")
                or parsed.query
                or parsed.fragment
            ):
                return None
        else:
            parsed = urlsplit(self.target)
            if (
                parsed.scheme != "http"
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
            ):
                return None
        try:
            host, port = parsed.hostname, parsed.port
        except ValueError:
            return None
        if port is None and self.method.upper() != "CONNECT":
            port = 80
        if host is None or port is None or not _valid_host(host):
            return None
        checked = (host.lower(), port)
        supplied = [value for name, value in self.headers if name.lower() == "host"]
        if len(supplied) > 1:
            return None
        if supplied and _host_authority(supplied[0], 80) != checked:
            return None
        return checked

    def body_length(self) -> int:
        if any(name.lower() == "transfer-encoding" for name, _ in self.headers):
            raise ValueError("Transfer coding is not accepted by this proxy.")
        if any(name.lower() in ("expect", "upgrade") for name, _ in self.headers):
            raise ValueError("Request protocol switching is not accepted by this proxy.")
        lengths = [value for name, value in self.headers if name.lower() == "content-length"]
        if len(lengths) > 1:
            raise ValueError("Duplicate content length is not accepted by this proxy.")
        connection_headers = self._connection_headers()
        for value in connection_headers:
            if not _HEADER_NAME.fullmatch(value):
                raise ValueError("The connection header is malformed.")
        if {"host", "content-length", "transfer-encoding", "proxy-authorization"}.intersection(
            connection_headers
        ):
            raise ValueError("The connection header names a protected header.")
        if not lengths:
            return 0
        if not lengths[0].isascii() or not lengths[0].isdigit():
            raise ValueError("The content length is malformed.")
        length = int(lengths[0])
        if length > _MAX_BODY_BYTES:
            raise ValueError("The content length is too large.")
        return length

    def forwarded_head(self, host: str, port: int) -> bytes:
        parsed = urlsplit(self.target)
        target = parsed.path or "/"
        if parsed.query:
            target = f"{target}?{parsed.query}"
        hop = _HOP | frozenset(self._connection_headers()) | {"host"}
        lines = [f"{self.method} {target} HTTP/1.1"]
        lines.extend(f"{name}: {value}" for name, value in self.headers if name.lower() not in hop)
        lines.append(f"Host: {_format_authority(host, port)}")
        lines.extend(("Connection: close", "", ""))
        return "\r\n".join(lines).encode("ascii")

    def _connection_headers(self) -> tuple[str, ...]:
        tokens: list[str] = []
        for name, value in self.headers:
            if name.lower() == "connection":
                tokens.extend(item.strip().lower() for item in value.split(","))
        return tuple(tokens)


def _valid_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_HOST.fullmatch(host))


def _host_authority(value: str, default_port: int) -> tuple[str, int] | None:
    if not value or any(character.isspace() for character in value):
        return None
    parsed = urlsplit(f"//{value}")
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    try:
        host, port = parsed.hostname, parsed.port or default_port
    except ValueError:
        return None
    if host is None or not _valid_host(host):
        return None
    return host.lower(), port


def _format_authority(host: str, port: int) -> str:
    address = f"[{host}]" if ":" in host else host
    return address if port == 80 else f"{address}:{port}"
