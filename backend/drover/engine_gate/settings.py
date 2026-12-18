"""Validated engine-gate configuration and caller address resolution."""

import asyncio
import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

ReadEnvironment = Callable[[str], str | None]
_MAX_INT64 = 2**63 - 1


def _items(value: str | None, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if value is None or not value.strip():
        return fallback
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _positive(value: str | None, fallback: int) -> int:
    if value is None or not value.isascii() or not value.isdigit():
        return fallback
    try:
        parsed = int(value, 10)
    except ValueError:
        return fallback
    return parsed if 0 < parsed <= _MAX_INT64 else fallback


@dataclass(frozen=True, slots=True)
class GateSettings:
    """The exact resource and identity bounds accepted in Docker request bodies."""

    max_body_bytes = 64 * 1024

    images: tuple[str, ...] = (
        "drover-sandbox:local",
        "drover-sandbox-desktop:local",
    )
    runtime: str | None = None
    users: tuple[str, ...] = ("user",)
    max_memory_bytes: int = 32 * 1024 * 1024 * 1024
    max_nano_cpus: int = 32 * 1_000_000_000
    max_pids: int = 8192
    mount_target: str = "/home/user"
    egress_alias: str = "drover-egress"

    @classmethod
    def from_environment(cls, read: ReadEnvironment) -> "GateSettings":
        defaults = cls()
        runtime = read("DROVER_GATE_RUNTIME")
        memory_mb = _positive(
            read("DROVER_GATE_MAX_MEMORY_MB"),
            defaults.max_memory_bytes // (1024 * 1024),
        )
        cpus = _positive(read("DROVER_GATE_MAX_CPUS"), defaults.max_nano_cpus // 1_000_000_000)
        if memory_mb > _MAX_INT64 // (1024 * 1024):
            memory_mb = defaults.max_memory_bytes // (1024 * 1024)
        if cpus > _MAX_INT64 // 1_000_000_000:
            cpus = defaults.max_nano_cpus // 1_000_000_000
        return cls(
            images=_items(read("DROVER_GATE_IMAGES"), defaults.images),
            runtime=runtime.strip() if runtime is not None and runtime.strip() else None,
            users=_items(read("DROVER_GATE_USERS"), defaults.users),
            max_memory_bytes=memory_mb * 1024 * 1024,
            max_nano_cpus=cpus * 1_000_000_000,
            max_pids=_positive(read("DROVER_GATE_MAX_PIDS"), defaults.max_pids),
        )


@dataclass(slots=True)
class GateAddresses:
    """Resolve allowed service names periodically and fail closed between refreshes."""

    names: tuple[str, ...]
    port: int
    upstream: str
    _known: frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address] = field(
        default_factory=frozenset, init=False
    )
    _asked: datetime = field(default=datetime.min.replace(tzinfo=UTC), init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)
    _remember: timedelta = field(default=timedelta(seconds=30), init=False)

    @classmethod
    def from_environment(cls, read: ReadEnvironment) -> "GateAddresses":
        port = _positive(read("DROVER_GATE_PORT"), 2375)
        if port > 65535:
            port = 2375
        names_value = read("DROVER_GATE_ALLOW_FROM")
        upstream_value = read("DROVER_GATE_UPSTREAM")
        return cls(
            names=(
                tuple(item.strip() for item in names_value.split(",") if item.strip())
                if names_value is not None
                else ("drover",)
            ),
            port=port,
            upstream=upstream_value if upstream_value is not None else "docker-proxy:2375",
        )

    async def is_allowed(self, peer: str | None) -> bool:
        if peer is None:
            return False
        try:
            address = ipaddress.ip_address(peer)
        except ValueError:
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if datetime.now(UTC) - self._asked > self._remember:
            await self._refresh()
        return address in self._known

    async def _refresh(self) -> None:
        async with self._lock:
            if datetime.now(UTC) - self._asked <= self._remember:
                return
            found: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
            loop = asyncio.get_running_loop()
            for name in self.names:
                try:
                    answers = await loop.getaddrinfo(name, None, type=socket.SOCK_STREAM)
                except socket.gaierror:
                    continue
                for answer in answers:
                    address = ipaddress.ip_address(answer[4][0])
                    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                        address = address.ipv4_mapped
                    found.add(address)
            self._known = frozenset(found)
            self._asked = datetime.now(UTC)


def split_endpoint(endpoint: str) -> tuple[str, int]:
    """Split a configured host:port endpoint, including a bracketed IPv6 host."""

    host, separator, port_text = endpoint.rpartition(":")
    if not separator or not host:
        raise ValueError("The gate upstream must be host:port.")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    port = int(port_text, 10)
    if not 0 < port <= 65535:
        raise ValueError("The gate upstream port must be from 1 through 65535.")
    return host, port
