"""Production entry point for the isolated engine gate."""

import asyncio
import logging
import os

from drover.engine_gate.server import GateServer
from drover.engine_gate.service import GateService
from drover.engine_gate.settings import GateAddresses, GateSettings, split_endpoint


async def _run() -> None:
    addresses = GateAddresses.from_environment(os.environ.get)
    settings = GateSettings.from_environment(os.environ.get)
    host, port = split_endpoint(addresses.upstream)

    async def open_upstream() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        # Exempt from the outbound address guard on purpose: the upstream is the socket proxy
        # beside the engine, a private address by design, read once from the operator's
        # environment (DROVER_GATE_UPSTREAM). No request can change where this connects.
        return await asyncio.open_connection(host, port)

    gate = GateServer(settings, open_upstream)
    await GateService(gate, addresses).run()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_run())


if __name__ == "__main__":
    main()
