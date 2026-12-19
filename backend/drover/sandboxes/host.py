"""Choose the sandbox adapter the deployment allows and compose it with its proxy listener."""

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
    DockerSettings,
    docker_provider_from_environment,
)
from drover.sandboxes.network_guard import SandboxRange

PROVIDER_SETTING = "Drover__Sandbox__Provider"
GATE_SETTING = "DROVER_ENGINE_GATE_URL"
_NO_PROVIDER = "none"
_E2B_KEY_SETTINGS = ("drover__sandbox__e2b__apikey", "drover__sandbox__e2b__apikeyfile")
# The adapters this server is built with, and whether each declares a hard isolation boundary.
# Declared here because the choice is made before any provider object exists.
_ADAPTERS = {"docker": False}
_MAX_SHOWN = 32


class SandboxSettingError(ValueError):
    """A sandbox setting the server cannot start with. The message names settings, never values."""


def _shown(value: str) -> str:
    # A value of another shape may be a key pasted into the wrong setting, so it is not repeated.
    if len(value) <= _MAX_SHOWN and all(c.isascii() and (c.isalnum() or c == "-") for c in value):
        return f'"{value}"'
    return "set to a value that is not a provider name"


def chosen_adapter(env: Mapping[str, str], policy: Policy) -> str | None:
    """The one sandbox adapter the operator's settings describe and the deployment allows.

    None means the server has no sandboxes, which is not an error. Unless the provider setting
    names one, the adapter is the one whose own settings are present; a detected adapter the
    SandboxAdapters rule leaves out is not registered. A named adapter whose settings are missing,
    an unknown name, or a named adapter the rule leaves out stops the server.
    """
    settings = {key.lower(): value for key, value in env.items()}
    named = (settings.get(PROVIDER_SETTING.lower()) or "").strip()
    docker = bool((env.get(GATE_SETTING) or "").strip())
    allowed = policy.allows_sandbox_adapter(hard_boundary=_ADAPTERS["docker"])
    if not named:
        if any((settings.get(key) or "").strip() for key in _E2B_KEY_SETTINGS):
            # The other server would use E2B here and let Docker give way. This one has no E2B
            # adapter, and Docker is never a silent stand-in for a hard boundary.
            raise SandboxSettingError(
                "Drover__Sandbox__E2B__ApiKey (or ApiKeyFile) is set, but this server has no "
                f"E2B adapter. Set {PROVIDER_SETTING} to one of: "
                f"{', '.join([*_ADAPTERS, _NO_PROVIDER])}."
            )
        if docker and not allowed:
            logging.getLogger(__name__).warning(
                "The Docker sandbox adapter is configured but not registered: the SandboxAdapters "
                "rule is %s and Docker has no hard isolation boundary. This server has no sandboxes",
                policy.values["SandboxAdapters"],
            )
        return "docker" if docker and allowed else None
    if named.lower() == _NO_PROVIDER:
        return None
    if named.lower() not in _ADAPTERS:
        raise SandboxSettingError(
            f"{PROVIDER_SETTING} is {_shown(named)}, which is not a sandbox provider this server "
            f"has. Use one of: {', '.join([*_ADAPTERS, _NO_PROVIDER])}."
        )
    if not docker:
        raise SandboxSettingError(f"{PROVIDER_SETTING} is docker, but {GATE_SETTING} is not set.")
    if not allowed:
        raise SandboxSettingError(
            f"{PROVIDER_SETTING} is docker, but this deployment's SandboxAdapters rule is "
            f"{policy.values['SandboxAdapters']}, which leaves out a provider without a hard "
            f"isolation boundary. Name a provider with one, or {_NO_PROVIDER}."
        )
    return "docker"


def guarded_range(env: Mapping[str, str], *, has_provider: bool) -> SandboxRange | None:
    """The addresses the application refuses connections on: the Docker sandbox networks' block.

    None where no sandbox network exists: without the Docker adapter, or without the egress proxy
    that is the only reason the server is attached to a sandbox's network.
    """
    if not has_provider or not env.get("DROVER_EGRESS_PORT"):
        return None
    return SandboxRange((env.get("DROVER_SANDBOX_SUBNET") or DockerSettings().subnet).strip())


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
    if chosen_adapter(os.environ, policy) is None:
        # No adapter, no sandbox network: the proxy has nobody to serve and does not listen.
        yield None
        return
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
