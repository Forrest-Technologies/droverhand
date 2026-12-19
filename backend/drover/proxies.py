"""Believe a forwarded client address and scheme only from the reverse proxies the operator named.

With no proxy named, no forwarded header is read: a client cannot claim an address or a scheme by
sending one. Only the last hop is believed, so the address is the one the named proxy itself saw.
"""

import re
from collections.abc import Mapping
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
)

from starlette.types import Scope

SETTING = "Drover:Proxy:TrustedAddresses"
_PREFIX = "drover__proxy__trustedaddresses__"
_HOST_SWITCHES = frozenset(
    {
        "forwardedheaders_enabled",
        "aspnetcore_forwardedheaders_enabled",
        "dotnet_forwardedheaders_enabled",
    }
)
# No IPv4 range wider than a /8 and no IPv6 range wider than a /32 names one operator's proxies.
_WIDEST = {4: 8, 6: 32}
_SCHEME = re.compile(rb"[A-Za-z][A-Za-z0-9+.\-]*")
_PORT = re.compile(r"[0-9]{1,5}")
_VERDICTS = 4096

type _Address = IPv4Address | IPv6Address
type _Network = IPv4Network | IPv6Network


class ProxySettingError(ValueError):
    """The message names the setting and the entry. A proxy address is not a secret."""


def _not_plain(entry: str) -> ProxySettingError:
    return ProxySettingError(
        f"{SETTING} holds '{entry}', which is not a plain address or network: write an address "
        "such as 10.0.0.5 or fd00::5, or a network such as 10.0.0.0/24 or fd00::/64, in decimal "
        "with no leading zeros and no zone."
    )


def _plain_ipv4(text: str) -> bool:
    try:
        return str(IPv4Address(text)) == text
    except ValueError:
        return False


def _plain_address(text: str, entry: str) -> _Address:
    """Only the plain form is read, so no entry can mean a different address than the one meant."""
    try:
        address = ip_address(text)
    except ValueError:
        raise _not_plain(entry) from None
    plain = (
        _plain_ipv4(text)
        if isinstance(address, IPv4Address)
        else "%" not in text and ("." not in text or _plain_ipv4(text[text.rindex(":") + 1 :]))
    )
    if not plain:
        raise _not_plain(entry)
    return address


def _network(entry: str, address: _Address, prefix_text: str) -> _Network:
    if (
        not 1 <= len(prefix_text) <= 3
        or not prefix_text.isascii()
        or not prefix_text.isdecimal()
        or (len(prefix_text) > 1 and prefix_text[0] == "0")
    ):
        raise _not_plain(entry)
    prefix = int(prefix_text)
    if prefix > address.max_prefixlen:
        raise _not_plain(entry)
    widest = _WIDEST[address.version]
    if prefix < widest:
        raise ProxySettingError(
            f"{SETTING} holds '{entry}', which is too wide to name a proxy: any address in it "
            "could claim to be any client and connect over HTTPS, and the sign-in limit could be "
            f"dodged from it. Name the proxy's own network, no wider than /{widest}."
        )
    network: _Network = (
        IPv4Network((address, prefix), strict=False)
        if isinstance(address, IPv4Address)
        else IPv6Network((address, prefix), strict=False)
    )
    if network.network_address != address:
        raise ProxySettingError(
            f"{SETTING} holds '{entry}', which names an address inside a network rather than the "
            f"network. Write it as {network.network_address}/{prefix}, or name the one address "
            "without a prefix."
        )
    # IPv4-mapped and IPv4-compatible addresses all start with 80 zero bits.
    if isinstance(address, IPv6Address) and not int(address) >> 48:
        raise ProxySettingError(
            f"{SETTING} holds '{entry}', which takes in IPv4 addresses: they reach the server "
            "written in IPv6 form, so this range could trust any IPv4 client. Write an IPv4 "
            "range as its IPv4 network, such as 10.0.0.0/24."
        )
    return network


def _last(current: bytes | None, line: bytes) -> bytes | None:
    """The last non-empty comma-separated value of a header that may span several lines."""
    for part in reversed(line.split(b",")):
        value = part.strip(b" \t")
        if len(value) > 1 and value[:1] == b'"' and value[-1:] == b'"':
            value = value[1:-1]
        if value:
            return value
    return current


def _endpoint(text: str) -> tuple[str, int] | None:
    """An address with an optional port: 1.2.3.4, 1.2.3.4:5, fd00::5, [fd00::5] or [fd00::5]:5."""
    port = ""
    if text.startswith("["):
        host, bracket, rest = text[1:].partition("]")
        if not bracket or (rest and not rest.startswith(":")):
            return None
        port = rest[1:] if rest else "0"
    elif text.count(":") == 1:
        host, _, port = text.partition(":")
    else:
        host, port = text, "0"
    if "%" in host or not _PORT.fullmatch(port) or int(port) > 65535:
        return None
    try:
        return str(ip_address(host)), int(port)
    except ValueError:
        return None


class TrustedProxies:
    """Entries are parsed once at startup; a request costs one lookup of its peer's verdict."""

    __slots__ = ("_addresses", "_networks", "_verdicts")

    def __init__(self, entries: list[str]) -> None:
        addresses: set[_Address] = set()
        networks: list[_Network] = []
        for entry in entries:
            text, slash, prefix = entry.partition("/")
            address = _plain_address(text, entry)
            if slash:
                networks.append(_network(entry, address, prefix))
            else:
                addresses.add(address)
        self._addresses = frozenset(addresses)
        self._networks = tuple(networks)
        self._verdicts: dict[str, bool] = {}

    def __bool__(self) -> bool:
        return bool(self._addresses or self._networks)

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "TrustedProxies":
        """Reads Drover__Proxy__TrustedAddresses__0, __1 and so on, whatever their letter case."""
        entries = []
        for key, value in env.items():
            lowered = key.lower()
            if lowered in _HOST_SWITCHES and value.lower() == "true":
                raise ProxySettingError(
                    "ASPNETCORE_FORWARDEDHEADERS_ENABLED is on. Turn it off and name the proxy "
                    f"in {SETTING} instead."
                )
            if lowered.startswith(_PREFIX):
                entries.append(value)
        return cls(entries)

    def trusts(self, peer: str) -> bool:
        verdict = self._verdicts.get(peer)
        if verdict is None:
            verdict = self._known(peer)
            # A proxy's peers are few. Directly exposed, the table is dropped before it can grow.
            if len(self._verdicts) >= _VERDICTS:
                self._verdicts.clear()
            self._verdicts[peer] = verdict
        return verdict

    def apply(self, scope: Scope) -> None:
        """Replace the scope's client and scheme with the ones the trusted proxy reported."""
        peer = scope.get("client")
        if not peer or not self.trusts(peer[0]):
            return
        forwarded_for = forwarded_proto = None
        for name, value in scope["headers"]:
            if name == b"x-forwarded-for":
                forwarded_for = _last(forwarded_for, value)
            elif name == b"x-forwarded-proto":
                forwarded_proto = _last(forwarded_proto, value)
        if forwarded_for is not None:
            client = _endpoint(forwarded_for.decode("latin-1"))
            if client is None:
                # An address that cannot be read stops everything, the scheme included.
                return
            scope["client"] = client
        if forwarded_proto is not None and _SCHEME.fullmatch(forwarded_proto):
            scheme = forwarded_proto.decode("ascii").lower()
            if scope["type"] == "websocket":
                scheme = "wss" if scheme == "https" else "ws"
            scope["scheme"] = scheme

    def _known(self, peer: str) -> bool:
        try:
            address = ip_address(peer)
        except ValueError:
            return False
        # An IPv4 client can reach the server written in IPv6 form. It is matched as IPv4 too.
        mapped = address.ipv4_mapped if isinstance(address, IPv6Address) else None
        return (mapped is not None and self._holds(mapped)) or self._holds(address)

    def _holds(self, address: _Address) -> bool:
        return address in self._addresses or any(address in network for network in self._networks)
