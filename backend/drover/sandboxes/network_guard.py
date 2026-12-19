"""Keep sandboxes off the application port.

The server's container is attached to each Docker sandbox's network so the egress proxy can be
reached there. Its other ports are on that address too, so a connection that arrives on an
address inside the sandbox range is dropped before anything is read from it. The proxy has its
own listener and never passes through here, so a sandbox reaches the proxy and nothing else.
"""

import asyncio
import logging
import time
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Any, cast

from drover.sandboxes.docker_networks import subnet_pool

_LOG = logging.getLogger(__name__)
_VERDICTS = 4096
_LOG_EVERY_SECONDS = 60.0


class SandboxRange:
    """The block the Docker adapter numbers its sandbox networks from."""

    def __init__(self, block: str) -> None:
        self._network = subnet_pool(block)
        # A server has few local addresses, so each is decided once and then looked up.
        self._verdicts: dict[str, bool] = {}

    def admits(self, local: str) -> bool:
        """Whether a connection that arrived on this local address may reach the application."""
        verdict = self._verdicts.get(local)
        if verdict is None:
            verdict = self._outside(local)
            if len(self._verdicts) >= _VERDICTS:
                self._verdicts.clear()
            self._verdicts[local] = verdict
        return verdict

    def _outside(self, local: str) -> bool:
        try:
            address: IPv4Address | IPv6Address | None = ip_address(local)
        except ValueError:
            # An address that cannot be read is no proof of being outside the range.
            return False
        # An IPv4 connection can arrive on a dual-stack listener written in IPv6 form.
        if isinstance(address, IPv6Address):
            address = address.ipv4_mapped
        return address is None or address not in self._network


def guard_connections[P: asyncio.Protocol](
    server: type[P], sandboxes: SandboxRange | None
) -> type[P]:
    """The server's connection protocol, refusing what arrives on a sandbox network address.

    Decided once for each connection from the socket's own local address, before a byte is read:
    cheaper than a check on every request, and no header, forwarded or not, is ever consulted. A
    WebSocket starts as a request on the same connection, so it is covered. Where no sandbox
    network exists the protocol is returned as it is.
    """
    if sandboxes is None:
        return server
    admits = sandboxes.admits
    made, lost = server.connection_made, server.connection_lost
    logged = [float("-inf"), 0.0]

    def connection_made(self: Any, transport: asyncio.BaseTransport) -> None:
        # A TCP socket names its local end as (host, port, ...). Anything else is not a network
        # a sandbox is on.
        local = transport.get_extra_info("sockname")
        if isinstance(local, (tuple, list)) and local and not admits(str(local[0])):
            self._sandbox_dropped = True
            _warn(logged)
            cast("asyncio.Transport", transport).abort()
            return
        made(self, transport)

    def connection_lost(self: Any, exc: Exception | None) -> None:
        if not self._sandbox_dropped:
            lost(self, exc)

    return cast(
        "type[P]",
        type(
            server.__name__,
            (server,),
            {
                "_sandbox_dropped": False,
                "connection_made": connection_made,
                "connection_lost": connection_lost,
            },
        ),
    )


def _warn(logged: list[float]) -> None:
    # A sandbox can open connections as fast as it likes. The log says so once a minute.
    logged[1] += 1
    now = time.monotonic()
    if now - logged[0] >= _LOG_EVERY_SECONDS:
        _LOG.warning(
            "A request to the application on a sandbox network address was dropped (%d since "
            "the last such line)",
            logged[1],
        )
        logged[0], logged[1] = now, 0
