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
    }
)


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
        return host.lower(), port

    def forwarded_head(self) -> bytes:
        parsed = urlsplit(self.target)
        target = parsed.path or "/"
        if parsed.query:
            target = f"{target}?{parsed.query}"
        lines = [f"{self.method} {target} HTTP/1.1"]
        lines.extend(f"{name}: {value}" for name, value in self.headers if name.lower() not in _HOP)
        if self.header("host") is None:
            lines.append(f"Host: {parsed.netloc}")
        lines.extend(("Connection: close", "", ""))
        return "\r\n".join(lines).encode("ascii")


def _valid_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_HOST.fullmatch(host))
