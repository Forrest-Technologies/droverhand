"""Outbound HTTP transport with DroverHand address policy enforcement."""

import asyncio
import ipaddress
import json
import socket
from dataclasses import dataclass
from typing import Self
from urllib.parse import SplitResult, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult


class OutboundBlockedError(ConnectionError):
    pass


class ValidatedResolver(AbstractResolver):
    def __init__(self, allow_private_network: bool) -> None:
        self._allow_private_network = allow_private_network

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_UNSPEC,
    ) -> list[ResolveResult]:
        addresses = await _resolve(host, port, family)
        if not addresses:
            raise OSError(f"The host {host} has no addresses.")
        if not self._allow_private_network:
            refused = [address for address in addresses if _is_refused(address[0])]
            if refused:
                raise OutboundBlockedError(
                    "This server does not allow requests to private addresses."
                )
        return [
            ResolveResult(
                hostname=host,
                host=address,
                port=found_port,
                family=found_family,
                proto=socket.IPPROTO_TCP,
                flags=0,
            )
            for address, found_port, found_family in addresses
        ]

    async def close(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class JsonResponse:
    status: int
    body: object


class SecureTransport:
    """No-proxy, no-cookie, no-redirect transport with checked DNS resolution."""

    def __init__(
        self,
        base_url: str,
        *,
        allow_private_network: bool,
        timeout_seconds: float = 120,
        max_json_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        if max_json_bytes < 1024 or max_json_bytes > 8 * 1024 * 1024:
            raise ValueError("JSON response limit must be between 1 KiB and 8 MiB.")
        self._base = _validate_base_url(base_url, allow_private_network)
        self._max_json_bytes = max_json_bytes
        connector = aiohttp.TCPConnector(
            resolver=ValidatedResolver(allow_private_network),
            use_dns_cache=True,
            ttl_dns_cache=300,
        )
        self._session = aiohttp.ClientSession(
            connector=connector,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=timeout_seconds),
            trust_env=False,
        )

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: object | None = None,
    ) -> JsonResponse:
        async with self._session.request(
            method,
            self.url(path),
            headers=headers,
            json=body,
            allow_redirects=False,
        ) as response:
            raw = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                raw.extend(chunk)
                if len(raw) > self._max_json_bytes:
                    raise ValueError("Provider response exceeds its JSON size limit.")
            payload = json.loads(raw)
            return JsonResponse(response.status, payload)

    async def request_form_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        form: dict[str, str],
    ) -> JsonResponse:
        async with self._session.request(
            method,
            self.url(path),
            headers=headers,
            data=form,
            allow_redirects=False,
        ) as response:
            raw = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                raw.extend(chunk)
                if len(raw) > self._max_json_bytes:
                    raise ValueError("Provider response exceeds its JSON size limit.")
            payload = json.loads(raw)
            return JsonResponse(response.status, payload)

    def stream(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: object | None = None,
    ) -> aiohttp.client._RequestContextManager:
        return self._session.request(
            method,
            self.url(path),
            headers=headers,
            json=body,
            allow_redirects=False,
        )

    def stream_form(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        form: dict[str, str],
    ) -> aiohttp.client._RequestContextManager:
        return self._session.request(
            method,
            self.url(path),
            headers=headers,
            data=form,
            allow_redirects=False,
        )

    def url(self, path: str) -> str:
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Provider paths must be absolute paths on the configured origin.")
        relative = urlsplit(path)
        if relative.scheme or relative.netloc or relative.fragment:
            raise ValueError("Provider paths must stay on the configured origin.")
        prefix = self._base.path.rstrip("/")
        return self._base._replace(
            path=f"{prefix}{relative.path}",
            query=relative.query,
            fragment="",
        ).geturl()

    async def aclose(self) -> None:
        await self._session.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


def _validate_base_url(value: str, allow_private_network: bool) -> SplitResult:
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Provider address must use http or https.")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Provider address must contain a host and no user information.")
    if parsed.query or parsed.fragment:
        raise ValueError("Provider address must not contain a query or fragment.")
    try:
        literal = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        literal = None
    if literal is not None and not allow_private_network and _is_refused(str(literal)):
        raise OutboundBlockedError("This server does not allow requests to private addresses.")
    return parsed


async def _resolve(
    host: str,
    port: int,
    family: socket.AddressFamily,
) -> list[tuple[str, int, int]]:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        literal_family = socket.AF_INET6 if literal.version == 6 else socket.AF_INET
        return [(str(literal), port, literal_family)]
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(
        host,
        port,
        family=family,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )
    unique: dict[tuple[str, int, int], None] = {}
    for found_family, _, _, _, socket_address in found:
        address, found_port = socket_address[:2]
        unique[(address, found_port, found_family)] = None
    return list(unique)


def _is_refused(value: str) -> bool:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return True
        if address.sixtofour is not None:
            return not address.sixtofour.is_global
        if address in ipaddress.IPv6Network("64:ff9b:1::/48"):
            return True
        if address in ipaddress.IPv6Network("64:ff9b::/96"):
            return not ipaddress.IPv4Address(address.packed[-4:]).is_global
    return not address.is_global
