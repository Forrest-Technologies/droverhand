"""Outbound HTTP transport with DroverHand address policy enforcement."""

import asyncio
import ipaddress
import json
import re
import socket
from copy import copy
from dataclasses import dataclass
from typing import Self
from urllib.parse import SplitResult, urlsplit
from weakref import WeakSet

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from yarl import URL

_BLOCKED = "This server does not allow requests to private addresses."
_LOCAL_NAT64 = ipaddress.IPv6Network("64:ff9b:1::/48")
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")
# A last label of digits or 0x-hex makes the platform resolver read the whole
# host as an IPv4 address in one of its legacy forms.
_NUMERIC_LABEL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")
# A model may think in silence for minutes. How long it may write in all is a deployment's rule.
_STREAM_CONNECT_SECONDS = 15
_STREAM_SILENCE_SECONDS = 300
# How long a shared connection is kept for the next call. Load balancers commonly close one that was
# idle for 60 seconds, and a call sent as they do fails, so it is given up well before.
_SHARED_IDLE_SECONDS = 45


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
        if not self._allow_private_network and any(
            is_refused_address(address[0]) for address in addresses
        ):
            raise OutboundBlockedError(_BLOCKED)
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


class OutboundConnections:
    """Connections that many transports of one process take turns on, so that a call does not pay
    for a TCP and a TLS handshake each time.

    Only idle connections are shared. A key, a header and a cookie belong to a request or to the
    transport that sends it, never to a connection. A connection already open passes no address
    check when it is used again, so those opened where private addresses are allowed are kept
    apart from those opened where they are not.
    """

    def __init__(self) -> None:
        self._connectors: dict[bool, aiohttp.TCPConnector] = {}
        self._closed = False

    def guarded_connector(self, allow_private_network: bool) -> aiohttp.TCPConnector:
        """The connector for one address rule. ``aclose`` closes it; its users never do."""
        if self._closed:
            raise RuntimeError("The process is stopping and opens no more connections.")
        connector = self._connectors.get(allow_private_network)
        if connector is None:
            # No limit of its own: a call waiting for another space's to end would time out. What
            # bounds the calls is how many runs the process takes at once.
            connector = self._connectors[allow_private_network] = guarded_connector(
                allow_private_network,
                limit=0,
                ttl_dns_cache=300,
                keepalive_timeout=_SHARED_IDLE_SECONDS,
            )
        return connector

    async def aclose(self) -> None:
        self._closed = True
        for connector in self._connectors.values():
            await connector.close()


class SecureTransport:
    """No-proxy, no-cookie, no-redirect transport with checked DNS resolution.

    With ``connections`` it borrows them and leaves them open when it closes, except those of
    answers not read to their end.
    """

    def __init__(
        self,
        base_url: str,
        *,
        allow_private_network: bool,
        timeout_seconds: float = 120,
        max_json_bytes: int = 8 * 1024 * 1024,
        model_stream_seconds: float = 30 * 60,
        connections: OutboundConnections | None = None,
    ) -> None:
        if max_json_bytes < 1024 or max_json_bytes > 8 * 1024 * 1024:
            raise ValueError("JSON response limit must be between 1 KiB and 8 MiB.")
        self._base = _validate_base_url(base_url, allow_private_network)
        self._max_json_bytes = max_json_bytes
        self._model_stream_seconds = model_stream_seconds
        self._stream_timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._answers: WeakSet[aiohttp.ClientResponse] = WeakSet()
        noting = aiohttp.TraceConfig()
        noting.on_request_end.append(self._note_answer)
        self._session = aiohttp.ClientSession(
            connector=connections.guarded_connector(allow_private_network)
            if connections
            else guarded_connector(allow_private_network, ttl_dns_cache=300),
            connector_owner=connections is None,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=self._stream_timeout,
            trust_env=False,
            trace_configs=[noting],
        )

    def for_model_stream(self) -> Self:
        """The same connections, for an answer read while a model writes it.

        What ``stream`` opens has a limit on connecting, one on silence, and one on the whole
        (``MaxModelStreamMinutes``), so a provider that says a little for ever does not hold a
        worker for ever. Closing either transport closes both.
        """
        streaming = copy(self)
        streaming._stream_timeout = aiohttp.ClientTimeout(
            total=self._model_stream_seconds,
            connect=_STREAM_CONNECT_SECONDS,
            sock_connect=_STREAM_CONNECT_SECONDS,
            sock_read=_STREAM_SILENCE_SECONDS,
        )
        return streaming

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
            timeout=self._stream_timeout,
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
        # A session that owns its connector closes every connection. One that borrows it would leave
        # an answer nobody reads any more running. Closing one read to its end does nothing.
        for answer in tuple(self._answers):
            answer.close()
        await self._session.close()

    async def _note_answer(
        self,
        _session: aiohttp.ClientSession,
        _context: object,
        ended: aiohttp.TraceRequestEndParams,
    ) -> None:
        self._answers.add(ended.response)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


def guarded_connector(
    allow_private_network: bool,
    *,
    limit: int = 100,
    limit_per_host: int = 0,
    ttl_dns_cache: int = 10,
    keepalive_timeout: float = 15,
) -> aiohttp.TCPConnector:
    """Build the one connector every outbound client uses.

    aiohttp asks its resolver only about names. A host it reads as an address
    literal skips the resolver, and its URL library turns several non-ASCII
    spellings into such a literal. The socket factory is the one step every
    connection passes, whatever the host looked like, so the rule is held there
    on the address the socket is about to connect to. It costs no lookup and no
    round trip: the address is already in hand.
    """
    return aiohttp.TCPConnector(
        resolver=ValidatedResolver(allow_private_network),
        socket_factory=None if allow_private_network else _checked_socket,
        use_dns_cache=True,
        ttl_dns_cache=ttl_dns_cache,
        limit=limit,
        limit_per_host=limit_per_host,
        keepalive_timeout=keepalive_timeout,
    )


def outbound_host(url: str, *, allow_private_network: bool) -> str:
    """Return the host a request to this address connects to, as aiohttp reads it.

    Refuses a host that only becomes an address after normalization, one in a
    legacy numeric form, one with a zone, and, unless private addresses are
    allowed, a literal the address rule refuses. A name is returned unresolved;
    the connector judges what it resolves to.
    """
    try:
        written = urlsplit(url).hostname
        host = URL(url).raw_host
    except ValueError as error:
        raise ValueError("The address has no valid host.") from error
    if not written or not host:
        raise ValueError("The address has no valid host.")
    literal = address_literal(host)
    if literal is not None:
        if not written.isascii():
            raise ValueError("Write an address host in plain digits.")
        if not allow_private_network and is_refused_address(literal):
            raise OutboundBlockedError(_BLOCKED)
    return host


def private_literal(url: str) -> bool:
    """Say whether the address names a refused address outright, without resolving a name."""
    literal = address_literal(outbound_host(url, allow_private_network=True))
    return literal is not None and is_refused_address(literal)


def is_refused_address(value: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Say whether the private-address rule refuses this address.

    Refused: anything that is not a public unicast address, every IPv4-mapped
    and IPv4-compatible IPv6 address, and local-use NAT64. A NAT64 or 6to4
    address is judged by the IPv4 address it carries.
    """
    address = ipaddress.ip_address(value) if isinstance(value, str) else value
    if isinstance(address, ipaddress.IPv4Address):
        return _refused_ipv4(address)
    if address.ipv4_mapped is not None or address in _IPV4_COMPATIBLE or address in _LOCAL_NAT64:
        return True
    if address.sixtofour is not None:
        return _refused_ipv4(address.sixtofour)
    if address in _NAT64:
        return _refused_ipv4(ipaddress.IPv4Address(address.packed[-4:]))
    return address.is_multicast or address.is_site_local or not address.is_global


def _refused_ipv4(address: ipaddress.IPv4Address) -> bool:
    # ipaddress counts multicast as global; nothing outbound may use it.
    return address.is_multicast or not address.is_global


def address_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Read a normalized host as an address, or None for a name. Refuses legacy numeric forms."""
    if ":" in host:
        if "%" in host:
            raise ValueError("An address host cannot name a zone.")
        return ipaddress.IPv6Address(host)
    if not _NUMERIC_LABEL.fullmatch(host.removesuffix(".").rpartition(".")[2]):
        return None
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError as error:
        raise ValueError("Write an IPv4 address host as four decimal numbers.") from error
    if str(address) != host:
        raise ValueError("Write an IPv4 address host as four decimal numbers.")
    return address


def _checked_socket(addr_info: aiohttp.AddrInfoType) -> socket.socket:
    family, kind, protocol, _, address = addr_info
    if is_refused_address(str(address[0])):
        raise OutboundBlockedError(_BLOCKED)
    return socket.socket(family=family, type=kind, proto=protocol)


def _validate_base_url(value: str, allow_private_network: bool) -> SplitResult:
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Provider address must use http or https.")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Provider address must contain a host and no user information.")
    if parsed.query or parsed.fragment:
        raise ValueError("Provider address must not contain a query or fragment.")
    outbound_host(value, allow_private_network=allow_private_network)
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
