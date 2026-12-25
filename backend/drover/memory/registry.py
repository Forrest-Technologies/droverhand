"""The memory services this server knows, and the one it is set to use."""

import os

from drover.memory.honcho import Honcho
from drover.memory.provider import MemoryProvider
from drover.policy import Policy

_SETTING = "Drover__Memory__Provider"
ADAPTERS: dict[str, type[MemoryProvider]] = {adapter.kind: adapter for adapter in (Honcho,)}
SETTINGS = (
    _SETTING,
    "Drover__Memory__RecallMaxCharacters",
    "Drover__Memory__RecallTimeoutSeconds",
    "Drover__Memory__RememberTimeoutSeconds",
    *(name for adapter in ADAPTERS.values() for name in adapter.settings),
)


def _configured(policy: Policy) -> type[MemoryProvider] | None:
    if not policy.enabled("AllowMemoryService"):
        return None
    kind = os.getenv(_SETTING, "").strip().lower()
    if not kind:
        return None
    if kind not in ADAPTERS:
        raise ValueError(
            f"{_SETTING} names a memory service this server does not know. Set it to one of: "
            f"{', '.join(sorted(ADAPTERS))}. Leave it empty for no memory service."
        )
    return ADAPTERS[kind]


def service_name(policy: Policy) -> str | None:
    """What people see this server's memory service called, or None when it has none."""
    adapter = _configured(policy)
    return adapter.name if adapter else None


def load_memory(policy: Policy) -> MemoryProvider | None:
    """The memory service this server is set to use, or None when it has none."""
    adapter = _configured(policy)
    return adapter.load(policy) if adapter else None
