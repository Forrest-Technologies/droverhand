"""Internal per-sandbox Docker networks with the server as the sole egress peer."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast
from urllib.parse import quote
from uuid import UUID

_API = "/v1.47"
_MAX_REPLY = 4 * 1024 * 1024
_NETWORK = re.compile(r"^drover-net-[0-9a-f]{32}$", re.ASCII)
_SERVER = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
_CREATE_GRACE = timedelta(minutes=10)


class NetworkError(RuntimeError):
    pass


class NetworkReply(Protocol):
    status: int
    body: bytes

    def json(self) -> dict[str, Any]: ...


class NetworkTransport(Protocol):
    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> NetworkReply: ...


class DockerNetworkSettler:
    """Create, repair, and remove networks accepted by EngineGate."""

    def __init__(
        self,
        engine: NetworkTransport,
        *,
        server_container: str,
        subnet: str,
        egress_port: int,
    ) -> None:
        self._engine = engine
        self._server_container = server_container
        self._subnet = subnet_pool(subnet)
        self._egress_port = egress_port
        self._server: str | None = None
        self._lock = asyncio.Lock()

    @property
    def ready(self) -> bool:
        return self._server is not None

    async def settle(self) -> bool:
        if self._egress_port <= 0:
            self._server = None
            return False
        async with self._lock:
            server = await self._find_server()
            if server is None:
                self._server = None
                return False
            if _SERVER.fullmatch(server) is None:
                self._server = None
                raise NetworkError("The sandbox server container identity was invalid.")
            self._server = server
            for item in (await self._managed())[:500]:
                await self._settle_one(item, server)
            return True

    async def _find_server(self) -> str | None:
        """Find this server's own container by id, then by exact name, through the list call.

        The gate and the socket proxy allow the list and refuse an inspect of any container
        that is not a sandbox, so the server is never looked up by inspecting it.
        """
        for kind, value in (
            ("id", self._server_container),
            ("name", f"^/{re.escape(self._server_container)}$"),
        ):
            filters = quote(json.dumps({kind: [value]}, separators=(",", ":")), safe="")
            reply = await self._engine.request("GET", f"{_API}/containers/json?filters={filters}")
            found = _rows(reply, "container")
            if len(found) == 1:
                identifier = found[0].get("Id")
                return identifier if isinstance(identifier, str) else ""
        return None

    async def ensure(self, container: str, key: UUID) -> tuple[str, str]:
        server = self._server
        if server is None:
            raise NetworkError("The sandbox egress network is not ready.")
        name = network_name(container)
        async with self._lock:
            found = await self._inspect(name)
            if found is None:
                reply = await self._engine.request(
                    "POST",
                    f"{_API}/networks/create",
                    {
                        "Name": name,
                        "Driver": "bridge",
                        "Internal": True,
                        "Labels": {
                            "drover.managed": "true",
                            "drover.key": str(key),
                            "drover.created": datetime.now(UTC).isoformat(),
                        },
                        "IPAM": {"Config": [{"Subnet": await self._next_subnet(key)}]},
                    },
                )
                if reply.status not in {201, 409}:
                    raise NetworkError("The sandbox egress network could not be created.")
                found = await self._inspect(name)
            if found is None or not self._safe(found, name, key):
                raise NetworkError("The sandbox egress network identity did not match.")
            identifier = found.get("Id")
            if not isinstance(identifier, str) or not identifier:
                raise NetworkError("The sandbox egress network has no id.")
            if server not in _members(found):
                await self._connect(name, server)
            return name, identifier

    async def remove(self, container: str) -> None:
        if self._egress_port <= 0:
            return
        name = network_name(container)
        async with self._lock:
            try:
                found = await self._inspect(name)
                if found is None:
                    return
                server = self._server
                if server is not None and server in _members(found):
                    await self._engine.request(
                        "POST",
                        f"{_API}/networks/{quote(name, safe='')}/disconnect",
                        {"Container": server, "Force": False},
                    )
                await self._engine.request("DELETE", f"{_API}/networks/{quote(name, safe='')}")
            except (NetworkError, OSError, TimeoutError):
                return

    async def _settle_one(self, item: Mapping[str, Any], server: str) -> None:
        name = item.get("Name")
        if not isinstance(name, str) or _NETWORK.fullmatch(name) is None:
            return
        found = await self._inspect(name)
        key = _network_key(name)
        if found is None or key is None or not self._safe(found, name, key):
            return
        members = _members(found)
        if not members - {server}:
            if _recent(found):
                return
            # Docker lists only active endpoints. A stopped container still needs the
            # original network ID on start. Only a confirmed absence permits cleanup.
            container = await self._engine.request(
                "GET", f"{_API}/containers/drover-{key.hex}/json"
            )
            if container.status != 404:
                return
            if server in members:
                await self._engine.request(
                    "POST",
                    f"{_API}/networks/{quote(name, safe='')}/disconnect",
                    {"Container": server, "Force": False},
                )
            await self._engine.request("DELETE", f"{_API}/networks/{quote(name, safe='')}")
        elif server not in members:
            await self._connect(name, server)

    async def _connect(self, name: str, server: str) -> None:
        reply = await self._engine.request(
            "POST",
            f"{_API}/networks/{quote(name, safe='')}/connect",
            {"Container": server, "EndpointConfig": {"Aliases": ["drover-egress"]}},
        )
        if reply.status not in {200, 201, 204}:
            raise NetworkError("The sandbox egress network could not reach its broker.")

    async def _inspect(self, name: str) -> dict[str, Any] | None:
        reply = await self._engine.request("GET", f"{_API}/networks/{quote(name, safe='')}")
        return None if reply.status == 404 else reply.json()

    async def _managed(self) -> list[dict[str, Any]]:
        filters = quote(json.dumps({"label": ["drover.managed=true"]}, separators=(",", ":")))
        reply = await self._engine.request("GET", f"{_API}/networks?filters={filters}")
        return _rows(reply, "network")

    async def _next_subnet(self, key: UUID) -> str:
        used = {block for item in await self._managed() for block in _subnets(item)}
        count = self._subnet.num_addresses // 8
        start = key.int % count
        for step in range(count):
            address = int(self._subnet.network_address) + ((start + step) % count) * 8
            candidate = str(ipaddress.IPv4Network((address, 29)))
            if candidate not in used:
                return candidate
        raise NetworkError("The sandbox subnet pool is full.")

    def _safe(self, network: Mapping[str, Any], name: str, key: UUID) -> bool:
        blocks = _subnets(network)
        if len(blocks) != 1:
            return False
        try:
            block = ipaddress.ip_network(next(iter(blocks)), strict=True)
        except ValueError:
            return False
        return bool(
            _matches(network, name, key)
            and network.get("Internal") is True
            and network.get("Driver") == "bridge"
            and isinstance(block, ipaddress.IPv4Network)
            and block.prefixlen == 29
            and block.subnet_of(self._subnet)
        )


def network_name(container: str) -> str:
    if not re.fullmatch(r"drover-[0-9a-f]{32}", container):
        raise NetworkError("The sandbox container name was invalid.")
    return f"drover-net-{container.removeprefix('drover-')}"


def _network_key(name: str) -> UUID | None:
    try:
        return UUID(hex=name.removeprefix("drover-net-")) if _NETWORK.fullmatch(name) else None
    except ValueError:
        return None


def _rows(reply: NetworkReply, what: str) -> list[dict[str, Any]]:
    if not 200 <= reply.status < 300 or len(reply.body) > _MAX_REPLY:
        raise NetworkError(f"The sandbox {what} list was unavailable.")
    try:
        value = json.loads(reply.body)
    except (UnicodeDecodeError, json.JSONDecodeError) as failure:
        raise NetworkError(f"The sandbox {what} list was invalid.") from failure
    if not isinstance(value, list) or len(value) > 100_000:
        raise NetworkError(f"The sandbox {what} list was invalid.")
    return [cast(dict[str, Any], item) for item in value if isinstance(item, dict)]


def subnet_pool(value: str) -> ipaddress.IPv4Network:
    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError as failure:
        raise ValueError("The Docker sandbox subnet is invalid.") from failure
    if (
        not isinstance(network, ipaddress.IPv4Network)
        or not network.is_private
        or not 8 <= network.prefixlen <= 24
    ):
        raise ValueError("The Docker sandbox subnet is invalid.")
    return network


def _members(network: Mapping[str, Any]) -> set[str]:
    value = network.get("Containers")
    return set(value) if isinstance(value, dict) else set()


def _matches(network: Mapping[str, Any], name: str, key: UUID) -> bool:
    labels = network.get("Labels")
    return bool(
        network.get("Name") == name
        and isinstance(labels, dict)
        and labels.get("drover.managed") == "true"
        and labels.get("drover.key") == str(key)
    )


def _subnets(network: Mapping[str, Any]) -> set[str]:
    ipam = network.get("IPAM")
    config = ipam.get("Config") if isinstance(ipam, dict) else None
    if not isinstance(config, list):
        return set()
    return {
        item["Subnet"]
        for item in config
        if isinstance(item, dict) and isinstance(item.get("Subnet"), str)
    }


def _recent(network: Mapping[str, Any]) -> bool:
    labels = network.get("Labels")
    raw = labels.get("drover.created") if isinstance(labels, dict) else None
    if not isinstance(raw, str):
        return False
    try:
        created = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if created.tzinfo is None:
        return False
    age = datetime.now(UTC) - created.astimezone(UTC)
    return timedelta(0) <= age < _CREATE_GRACE
