"""Named sandbox sizes and the rules for offering and saving them."""

from __future__ import annotations

from collections.abc import Mapping

from drover.policy import Policy
from drover.sandboxes.protocol import Capabilities

NAMED: tuple[tuple[str, str, int, int], ...] = (
    ("small", "Small", 1, 1024),
    ("standard", "Standard", 2, 2048),
    ("large", "Large", 4, 8192),
)
_LEAST_CPU = 1
_LEAST_MEMORY_MB = 256
_NOT_OFFERED = "This server does not offer that sandbox size. Choose one from the list."
_CUSTOM_ONLY = "Cores and memory are only for a custom size. Choose Custom, or clear them."
_NO_SIZE = "This server's sandbox provider cannot set a sandbox's size. Set Size to Default."
_LEAST_CPU_WORDS = "A custom size needs at least 1 core."
_LEAST_MEMORY_WORDS = "A custom size needs at least 256 MB of memory."
_NO_CPU = "This server's sandbox provider cannot set a sandbox's cores. Leave cores empty."
_NO_MEMORY = "This server's sandbox provider cannot set a sandbox's memory. Leave memory empty."


def limit_or_none(value: str) -> int | None:
    return None if value == "No limit" else int(value)


def can_set_size(capabilities: Capabilities | None) -> bool:
    return bool(capabilities and (capabilities.cpu_at_create or capabilities.memory_at_create))


def offered_sizes(capabilities: Capabilities | None, policy: Policy) -> list[dict[str, object]]:
    sizes: list[dict[str, object]] = []
    if not can_set_size(capabilities) or capabilities is None:
        return sizes
    max_cpu = limit_or_none(policy.values["MaxSandboxCpu"])
    max_memory = limit_or_none(policy.values["MaxSandboxMemoryMb"])
    for name, label, cpu, memory in NAMED:
        if (max_cpu is None or cpu <= max_cpu) and (max_memory is None or memory <= max_memory):
            parts = []
            if capabilities.cpu_at_create:
                parts.append("1 core" if cpu == 1 else f"{cpu} cores")
            if capabilities.memory_at_create:
                parts.append(f"{memory // 1024} GB")
            sizes.append(
                {
                    "name": name,
                    "label": f"{label} ({', '.join(parts)})",
                    "cpu": cpu,
                    "memoryMb": memory if capabilities.memory_at_create else None,
                }
            )
    return sizes


def ceiling_message(policy: Policy) -> str:
    cpu = limit_or_none(policy.values["MaxSandboxCpu"])
    memory = limit_or_none(policy.values["MaxSandboxMemoryMb"])
    cores = f"{cpu} cores" if cpu is not None else "any number of cores"
    amount = f"{memory} MB of memory" if memory is not None else "any amount of memory"
    return f"This server allows a sandbox of at most {cores} and {amount}."


def refused_size(
    settings: Mapping[str, object],
    capabilities: Capabilities | None,
    policy: Policy,
) -> str | None:
    size = settings.get("size")
    cpu = settings.get("cpu")
    memory = settings.get("memoryMb")
    if size is None:
        return _CUSTOM_ONLY if cpu is not None or memory is not None else None
    if size != "custom":
        if cpu is not None or memory is not None:
            return _CUSTOM_ONLY
        offered = {item["name"] for item in offered_sizes(capabilities, policy)}
        return None if size in offered else _NOT_OFFERED
    if not can_set_size(capabilities) or capabilities is None:
        return _NO_SIZE
    if capabilities.cpu_at_create:
        if type(cpu) is not int or cpu < _LEAST_CPU:
            return _LEAST_CPU_WORDS
    elif cpu is not None:
        return _NO_CPU
    if capabilities.memory_at_create:
        if type(memory) is not int or memory < _LEAST_MEMORY_MB:
            return _LEAST_MEMORY_WORDS
    elif memory is not None:
        return _NO_MEMORY
    max_cpu = limit_or_none(policy.values["MaxSandboxCpu"])
    max_memory = limit_or_none(policy.values["MaxSandboxMemoryMb"])
    over_cpu = type(cpu) is int and max_cpu is not None and cpu > max_cpu
    over_memory = type(memory) is int and max_memory is not None and memory > max_memory
    return ceiling_message(policy) if over_cpu or over_memory else None
