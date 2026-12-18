"""Compose the engine-gated Docker adapter with a separate sandbox proxy listener."""

import asyncio
import base64
import logging
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from drover.data import DatabasePool
from drover.egress import BrokerSettings, EgressBroker, EgressTokens
from drover.keys import private_bytes
from drover.policy import Policy
from drover.sandboxes.docker_adapter import (
    DockerAdapterError,
    DockerSandboxProvider,
    docker_provider_from_environment,
)


def proxy_config(env: Mapping[str, str]) -> tuple[BrokerSettings, list[bytes]] | None:
    if not env.get("DROVER_EGRESS_PORT"):
        return None
    settings = BrokerSettings.from_environment(env)
    if env.get("DROVER_ENGINE_GATE_URL") and settings.certificate_path:
        raise ValueError("The isolated Docker network uses an internal HTTP proxy")
    raw = private_bytes(Path(env["DROVER_EGRESS_KEYS_FILE"]))
    keys = [base64.b64decode(key, altchars=b"-_", validate=True) for key in raw.splitlines()]
    if not 1 <= len(keys) <= 8 or any(len(key) != 32 for key in keys):
        raise ValueError("Invalid egress keys")
    return settings, keys


async def settle(provider: DockerSandboxProvider) -> bool:
    try:
        return await provider.settle()
    except (DockerAdapterError, OSError) as error:
        logging.getLogger(__name__).warning(
            "Network settlement will retry after %s", type(error).__name__
        )
        return False


async def maintain(provider: DockerSandboxProvider, ready: bool) -> None:
    while True:
        await asyncio.sleep(300 if ready else 30)
        ready = await settle(provider)


@asynccontextmanager
async def sandbox_host(
    pool: DatabasePool, policy: Policy, *, listen: bool
) -> AsyncIterator[DockerSandboxProvider | None]:
    config = await asyncio.to_thread(proxy_config, os.environ)
    async with AsyncExitStack() as resources:
        issuer = None
        if config:
            settings, keys = config
            issuer = EgressTokens(keys).issue
            if listen:
                broker = EgressBroker(pool, policy, keys, settings)
                await broker.start()
                resources.push_async_callback(broker.close)
        provider = docker_provider_from_environment(issue_egress=issuer)
        if provider:
            resources.push_async_callback(provider.close)
            await provider.check()
        if config and provider:
            job = asyncio.create_task(
                maintain(provider, await settle(provider)), name="sandbox-networks"
            )
            try:
                yield provider
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        else:
            yield provider
