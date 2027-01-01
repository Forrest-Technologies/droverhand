"""Outbound HTTP transport with DroverHand address policy enforcement."""

import asyncio
import ipaddress
import json
import re
import socket
from collections import OrderedDict
from copy import copy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Self
from urllib.parse import SplitResult, urlsplit
from uuid import UUID
from weakref import WeakSet

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from yarl import URL

if TYPE_CHECKING:
    # The desktop connector shares this transport without the server's quota collector.
    from drover.providers.quotas import Quotas

_BLOCKED = "This server does not allow requests to private addresses."
_LOCAL_NAT64 = ipaddress.IPv6Network("64:ff9b:1::/48")
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")
# Where a server that a person hosts themselves can be: the private networks of RFC 1918, the shared
# range that VPNs such as Tailscale give out, and the unique local addresses of IPv6.
_OWN_SERVER = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv6Network("fc00::/7"),
)
# The addresses within those ranges at which clouds give a machine its credentials: Alibaba Cloud,
# Amazon and Google. The others use link-local addresses, which are in none of the ranges.
_METADATA = (
    ipaddress.IPv4Network("100.100.100.200/32"),
    ipaddress.IPv6Network("fd00:ec2::254/128"),
    ipaddress.IPv6Network("fd20:ce::254/128"),
)
# A last label of digits or 0x-hex makes the platform resolver read the whole
# host as an IPv4 address in one of its legacy forms.
_NUMERIC_LABEL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")
# A model may think in silence for minutes. How long it may write in all is a deployment's rule.
_STREAM_CONNECT_SECONDS = 15
_STREAM_SILENCE_SECONDS = 300
# How long a shared connection may lie idle and still be used again. A call sent in the instant the
# other end closes it fails, and is not sent again: aiohttp does not tell a request that got no
# answer at all from one whose answer had begun. 15 seconds is what the calls of one run have always
# had, and is well under the 30 to 75 seconds after which proxies and load balancers commonly close.
# A server that closes after 5 seconds, as some do that people host themselves, can still meet it.
_SHARED_IDLE_SECONDS = 15
# How long a shared connector goes on using the addresses it looked up. aiohttp keeps them when
# connecting to them fails, so this is also how long a provider that moved stays out of reach.
_SHARED_DNS_SECONDS = 10
# How many connectors are kept that no transport uses.
_SHARED_CONNECTORS = 64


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


type ConnectionUse = Literal["reply", "summary"]


@dataclass(frozen=True, slots=True)
class ConversationConnections:
    """The connections one conversation's calls with one set of credentials take turns on.

    An endpoint may send an answer nobody asked for on a connection that lies idle, and the next
    request on that connection reads it as its own. aiohttp does not look for one when it takes an
    idle connection, and one that comes after the next request is sent cannot be told apart at
    all. So a connection is used again only where its last answer was made for the same reader
    under the same rules: the same thread, bot, person, model connection and ``use``. A run that
    works for another, in a thread of its own, therefore shares nothing with the run it works
    for, and a summary shares nothing with a reply.
    """

    process: "OutboundConnections"
    space: UUID
    thread: UUID
    model_connection: UUID
    # None of these has a default: a caller that left one out would share across it unnoticed.
    person: UUID
    bot: UUID
    use: ConnectionUse

    def signed_in(self, person: UUID) -> "ConversationConnections":
        return replace(self, person=person)

    def borrow(self, allow_private_network: bool) -> "_Loan":
        return self.process.lend(self, allow_private_network)


type _Key = tuple[ConversationConnections, bool]


class _Loan:
    """One transport's use of a connector. The connector is in use for as long as this lives."""

    __slots__ = ("__weakref__", "connector", "key")

    def __init__(self, key: _Key, connector: aiohttp.TCPConnector) -> None:
        self.key = key
        self.connector = connector

    async def give_back(self) -> None:
        await self.key[0].process.take_back(self)


@dataclass(frozen=True, slots=True)
class _Kept:
    connector: aiohttp.TCPConnector
    # Weak, so a transport that was made and never closed does not hold its connector for good.
    loans: WeakSet[_Loan]


class OutboundConnections:
    """The connections a process keeps between calls, so that a conversation's next call does not
    pay for a TCP and a TLS handshake.

    ``ConversationConnections`` says who may use one again. A connection already open passes no
    address check when it is used again, so those opened where private addresses are allowed are
    also kept apart from those opened where they are not.

    An idle connection is never used after ``_SHARED_IDLE_SECONDS``, and is closed within about
    twice that. Of the connectors that nobody uses, the ``_SHARED_CONNECTORS`` last used are kept.
    """

    def __init__(self) -> None:
        # The least recently used first.
        self._kept: OrderedDict[_Key, _Kept] = OrderedDict()
        self._closed = False

    def of(
        self,
        space: UUID,
        thread: UUID,
        model_connection: UUID,
        *,
        person: UUID,
        bot: UUID,
        use: ConnectionUse,
    ) -> ConversationConnections:
        """What the calls of one ``use`` for ``person`` by ``bot`` in ``thread`` may borrow.
        ``thread`` is the run's own thread, so a child run's is not its parent's."""
        return ConversationConnections(self, space, thread, model_connection, person, bot, use)

    def lend(self, conversation: ConversationConnections, allow_private_network: bool) -> _Loan:
        if self._closed:
            raise RuntimeError("The process is stopping and opens no more connections.")
        key = (conversation, allow_private_network)
        kept = self._kept.get(key)
        if kept is None:
            # No limit of its own: a call waiting for another to end would time out. What bounds
            # the calls is how many runs the process takes at once.
            connector = guarded_connector(
                allow_private_network,
                limit=0,
                ttl_dns_cache=_SHARED_DNS_SECONDS,
                keepalive_timeout=_SHARED_IDLE_SECONDS,
            )
            kept = self._kept[key] = _Kept(connector, WeakSet())
        self._kept.move_to_end(key)
        loan = _Loan(key, kept.connector)
        kept.loans.add(loan)
        return loan

    async def take_back(self, loan: _Loan) -> None:
        kept = self._kept.get(loan.key)
        if kept is None:
            return
        kept.loans.discard(loan)
        self._kept.move_to_end(loan.key)
        unused = [key for key, found in self._kept.items() if not found.loans]
        # Taken out before the first wait, so that nobody borrows one that is being closed.
        old = [self._kept.pop(key) for key in unused[:-_SHARED_CONNECTORS]]
        for found in old:
            await found.connector.close()

    async def aclose(self) -> None:
        self._closed = True
        while self._kept:
            _, kept = self._kept.popitem()
            await kept.connector.close()


class SecureTransport:
    """No-proxy, no-cookie, no-redirect transport with checked DNS resolution.

    With ``connections`` it borrows them and leaves them open when it closes, except those of
    answers not read to their end. Without, its connections are its own and close with it. One that
    serves more than one conversation for as long as it lives must not ``reuse`` them, for the
    reason ``ConversationConnections`` gives: each request then opens a connection of its own.
    """

    def __init__(
        self,
        base_url: str,
        *,
        allow_private_network: bool,
        timeout_seconds: float = 120,
        max_json_bytes: int = 8 * 1024 * 1024,
        model_stream_seconds: float = 30 * 60,
        connections: ConversationConnections | None = None,
        reuse: bool = True,
        quotas: "Quotas | None" = None,
    ) -> None:
        if max_json_bytes < 1024 or max_json_bytes > 8 * 1024 * 1024:
            raise ValueError("JSON response limit must be between 1 KiB and 8 MiB.")
        self.quotas = quotas
        self._base = _validate_base_url(base_url, allow_private_network)
        self._max_json_bytes = max_json_bytes
        self._model_stream_seconds = model_stream_seconds
        self._stream_timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._answers: WeakSet[aiohttp.ClientResponse] = WeakSet()
        noting = aiohttp.TraceConfig()
        noting.on_request_end.append(self._note_answer)
        self._loan = connections.borrow(allow_private_network) if connections else None
        self._session = aiohttp.ClientSession(
            connector=self._loan.connector
            if self._loan
            else guarded_connector(allow_private_network, ttl_dns_cache=300, reuse=reuse),
            connector_owner=self._loan is None,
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
        if self._loan is not None:
            await self._loan.give_back()

    async def _note_answer(
        self,
        _session: aiohttp.ClientSession,
        _context: object,
        ended: aiohttp.TraceRequestEndParams,
    ) -> None:
        self._answers.add(ended.response)
        if self.quotas and (ended.response.status < 300 or ended.response.status == 429):
            self.quotas.headers(ended.response.headers, datetime.now(UTC))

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
    reuse: bool = True,
    own_server: bool = False,
) -> aiohttp.TCPConnector:
    """Build the one connector every outbound client uses.

    aiohttp asks its resolver only about names. A host it reads as an address
    literal skips the resolver, and its URL library turns several non-ASCII
    spellings into such a literal. The socket factory is the one step every
    connection passes, whatever the host looked like, so the rule is held there
    on the address the socket is about to connect to. It costs no lookup and no
    round trip: the address is already in hand.

    ``own_server`` is for a person's own computer that connects to the one server the person chose,
    and for nothing else. It also allows the addresses ``is_refused_own_server`` names. The name of
    such a server may have a link-local address too, so only the address in use is judged.
    """
    checked = _own_server_socket if own_server else _checked_socket
    return aiohttp.TCPConnector(
        resolver=ValidatedResolver(allow_private_network or own_server),
        socket_factory=None if allow_private_network else checked,
        use_dns_cache=True,
        ttl_dns_cache=ttl_dns_cache,
        limit=limit,
        limit_per_host=limit_per_host,
        # aiohttp takes no limit on idle connections where it keeps none.
        keepalive_timeout=keepalive_timeout if reuse else None,
        force_close=not reuse,
    )


def outbound_host(url: str, *, allow_private_network: bool, own_server: bool = False) -> str:
    """Return the host a request to this address connects to, as aiohttp reads it.

    Refuses a host that only becomes an address after normalization, one in a
    legacy numeric form, one with a zone, and, unless private addresses are
    allowed, a literal the address rule refuses. A name is returned unresolved;
    the connector judges what it resolves to. ``own_server`` is as in
    ``guarded_connector``.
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
        refused = is_refused_own_server if own_server else is_refused_address
        if not allow_private_network and refused(literal):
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


def is_refused_own_server(value: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Say whether a computer must not connect to its person's own server at this address.

    Refused: what ``is_refused_address`` refuses, but for the ranges of ``_OWN_SERVER``. An IPv6
    address that carries an IPv4 address of those ranges stays refused, whatever its form.
    """
    address = ipaddress.ip_address(value) if isinstance(value, str) else value
    own = any(address in network for network in _OWN_SERVER)
    if own and not any(address in network for network in _METADATA):
        return False
    return is_refused_address(address)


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


def _own_server_socket(addr_info: aiohttp.AddrInfoType) -> socket.socket:
    family, kind, protocol, _, address = addr_info
    if is_refused_own_server(str(address[0])):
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
