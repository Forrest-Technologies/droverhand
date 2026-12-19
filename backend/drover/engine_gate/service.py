"""TCP listener for the isolated engine gate."""

import asyncio
import logging

from drover.engine_gate.server import GateServer
from drover.engine_gate.settings import GateAddresses


class GateService:
    """Accept only configured callers and bound concurrent work."""

    max_connections = 256

    def __init__(
        self,
        gate: GateServer,
        addresses: GateAddresses,
        logger: logging.Logger | None = None,
    ) -> None:
        self._gate = gate
        self._addresses = addresses
        self._logger = logger or logging.getLogger(__name__)
        self._active = 0

    async def run(self) -> None:
        server = await asyncio.start_server(
            self._accept,
            host="0.0.0.0",  # noqa: S104 - isolated sidecar listens on its private network.
            port=self._addresses.port,
        )
        self._logger.info("The docker gate is listening on port %s", self._addresses.port)
        async with server:
            await server.serve_forever()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer_info = writer.get_extra_info("peername")
        peer = peer_info[0] if isinstance(peer_info, tuple) and peer_info else None
        if self._active >= self.max_connections:
            self._logger.warning(
                "The docker gate dropped a connection from an address it does not serve"
            )
            await self._close(writer)
            return
        self._active += 1
        try:
            if not isinstance(peer, str) or not await self._addresses.is_allowed(peer):
                self._logger.warning(
                    "The docker gate dropped a connection from an address it does not serve"
                )
                return
            await self._gate.serve(reader, writer, peer)
        finally:
            try:
                try:
                    await GateServer.finish(reader, writer)
                finally:
                    await self._close(writer)
            finally:
                self._active -= 1

    @staticmethod
    async def _close(writer: asyncio.StreamWriter) -> None:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=2)
        except (OSError, RuntimeError, TimeoutError):
            return
