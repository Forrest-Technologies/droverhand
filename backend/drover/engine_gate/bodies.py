"""Fail-closed allowlists for Docker API request bodies."""

import json
import re
from collections.abc import Collection
from typing import Any

from drover.engine_gate.settings import GateSettings

_CONTAINER = re.compile(r"^drover-[0-9a-f]{32}$", re.ASCII)
_NETWORK = re.compile(r"^drover-net-[0-9a-f]{32}$", re.ASCII)
_ANY_CONTAINER = re.compile(r"^(?:[0-9a-f]{64}|drover-[0-9a-f]{32})$", re.ASCII)
_SMALL_BLOCK = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}/29$", re.ASCII)
_TMPFS_OPTIONS = re.compile(r"^[a-z0-9=,]+$", re.ASCII)
_PLAIN_WORD = re.compile(r"^[A-Za-z]{1,32}$", re.ASCII)
_TEMP_MOUNT = "/tmp"  # noqa: S108 - Docker mount target, not host temporary storage.


class _DuplicateKey(ValueError):
    pass


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise _DuplicateKey(name)
        result[name] = value
    return result


def _depth(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + max((_depth(item) for item in value.values()), default=0)
    if isinstance(value, list):
        return 1 + max((_depth(item) for item in value), default=0)
    return 1


def _utf16_length(text: str) -> int | None:
    try:
        return len(text.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        return None


def _parse(body: bytes) -> dict[str, Any] | None:
    try:
        text = body.decode("utf-8")
        if text.startswith("\ufeff"):
            return None
        value = json.loads(
            text,
            object_pairs_hook=_object,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        if _depth(value) > 8:
            return None
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        RecursionError,
        _DuplicateKey,
    ):
        return None
    return value if isinstance(value, dict) else None


def _keys(value: Any, where: str, allowed: Collection[str]) -> str | None:
    if not isinstance(value, dict):
        return where
    unknown = next((name for name in value if name not in allowed), None)
    if unknown is None:
        return None
    return f"{where}.{unknown if _PLAIN_WORD.fullmatch(unknown) else 'key'}"


def _text(value: dict[str, Any], name: str, allowed: Collection[str]) -> str | None:
    return None if isinstance(value.get(name), str) and value[name] in allowed else name


def _named(value: dict[str, Any], name: str, shape: re.Pattern[str]) -> str | None:
    item = value.get(name)
    return None if isinstance(item, str) and shape.fullmatch(item) else name


def _flag(value: dict[str, Any], name: str, *, required: bool, must: bool | None) -> str | None:
    if name not in value:
        return name if required else None
    item = value[name]
    return None if isinstance(item, bool) and (must is None or item is must) else name


def _limit(value: dict[str, Any], name: str, ceiling: int) -> str | None:
    item = value.get(name)
    return None if type(item) is int and 0 < item <= ceiling else name


def _strings(
    value: dict[str, Any], name: str, *, required: bool, most: int, longest: int
) -> str | None:
    if name not in value:
        return name if required else None
    items = value[name]
    if not isinstance(items, list) or len(items) > most:
        return name
    return (
        None
        if all(
            isinstance(item, str)
            and (length := _utf16_length(item)) is not None
            and length <= longest
            for item in items
        )
        else name
    )


def _exactly(value: dict[str, Any], name: str, only: str) -> str | None:
    return None if value.get(name) == [only] else name


def _labels(value: dict[str, Any], name: str, *, required: bool) -> str | None:
    if name not in value:
        return name if required else None
    labels = value[name]
    if not isinstance(labels, dict) or len(labels) > 32:
        return name
    return (
        None
        if all(
            key.startswith("drover.")
            and (key_length := _utf16_length(key)) is not None
            and key_length <= 128
            and isinstance(item, str)
            and (item_length := _utf16_length(item)) is not None
            and item_length <= 1024
            for key, item in labels.items()
        )
        else name
    )


def container_create(body: bytes, name: str, settings: GateSettings) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    return (
        _keys(root, "body", {"Image", "User", "Cmd", "Env", "Labels", "HostConfig"})
        or _text(root, "Image", settings.images)
        or _text(root, "User", settings.users)
        or _strings(root, "Cmd", required=True, most=32, longest=4096)
        or _strings(root, "Env", required=True, most=256, longest=8192)
        or _labels(root, "Labels", required=True)
        or _host_config(root, name, settings)
    )


def exec_create(body: bytes, settings: GateSettings) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    allowed = {
        "AttachStdin",
        "AttachStdout",
        "AttachStderr",
        "Tty",
        "WorkingDir",
        "Env",
        "Cmd",
        "User",
        "Privileged",
    }
    refused = _keys(root, "body", allowed)
    for name in ("AttachStdin", "AttachStdout", "AttachStderr", "Tty"):
        refused = refused or _flag(root, name, required=False, must=None)
    refused = refused or _flag(root, "Privileged", required=False, must=False)
    if refused is None and "User" in root:
        refused = _text(root, "User", settings.users)
    if refused is None and "WorkingDir" in root:
        folder = root["WorkingDir"]
        folder_length = _utf16_length(folder) if isinstance(folder, str) else None
        if folder_length is None or folder_length > 4096:
            refused = "WorkingDir"
    return (
        refused
        or _strings(root, "Env", required=False, most=256, longest=8192)
        or _strings(root, "Cmd", required=True, most=256, longest=65536)
    )


def volume_create(body: bytes) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    return (
        _keys(root, "body", {"Name", "Labels"})
        or _named(root, "Name", _CONTAINER)
        or _labels(root, "Labels", required=False)
    )


def network_create(body: bytes) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    return (
        _keys(root, "body", {"Name", "Driver", "Internal", "Labels", "IPAM"})
        or _named(root, "Name", _NETWORK)
        or _text(root, "Driver", {"bridge"})
        or _flag(root, "Internal", required=True, must=True)
        or _labels(root, "Labels", required=True)
        or _ipam(root)
    )


def network_connect(body: bytes, settings: GateSettings) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    refused = _keys(root, "body", {"Container", "EndpointConfig"}) or _named(
        root, "Container", _ANY_CONTAINER
    )
    if refused is not None:
        return refused
    endpoint = root.get("EndpointConfig")
    if not isinstance(endpoint, dict):
        return "EndpointConfig"
    refused = _keys(endpoint, "EndpointConfig", {"Aliases"}) or _strings(
        endpoint, "Aliases", required=True, most=1, longest=64
    )
    aliases = endpoint.get("Aliases")
    if refused is not None or not isinstance(aliases, list) or len(aliases) != 1:
        return refused or "Aliases"
    return None if aliases[0] == settings.egress_alias else "Aliases"


def network_disconnect(body: bytes) -> str | None:
    root = _parse(body)
    if root is None:
        return "not_json"
    return (
        _keys(root, "body", {"Container", "Force"})
        or _named(root, "Container", _ANY_CONTAINER)
        or _flag(root, "Force", required=False, must=None)
    )


def is_container_name(text: str) -> bool:
    return _CONTAINER.fullmatch(text) is not None


def _host_config(root: dict[str, Any], name: str, settings: GateSettings) -> str | None:
    host = root.get("HostConfig")
    if not isinstance(host, dict):
        return "HostConfig"
    allowed = {
        "Memory",
        "MemorySwap",
        "NanoCpus",
        "PidsLimit",
        "CapDrop",
        "SecurityOpt",
        "ReadonlyRootfs",
        "NetworkMode",
        "Init",
        "Privileged",
        "Runtime",
        "Tmpfs",
        "Mounts",
        "RestartPolicy",
        "ShmSize",
    }
    refused = (
        _keys(host, "HostConfig", allowed)
        or _limit(host, "Memory", settings.max_memory_bytes)
        or _limit(host, "MemorySwap", settings.max_memory_bytes)
    )
    if refused is None and host["MemorySwap"] != host["Memory"]:
        refused = "MemorySwap"
    refused = (
        refused
        or _limit(host, "NanoCpus", settings.max_nano_cpus)
        or _limit(host, "PidsLimit", settings.max_pids)
    )
    if refused is None and "ShmSize" in host:
        refused = _limit(host, "ShmSize", settings.max_memory_bytes)
    return (
        refused
        or _exactly(host, "CapDrop", "ALL")
        or _exactly(host, "SecurityOpt", "no-new-privileges")
        or _flag(host, "ReadonlyRootfs", required=True, must=True)
        or _flag(host, "Init", required=False, must=None)
        or _flag(host, "Privileged", required=False, must=False)
        or _network_mode(host, name)
        or _runtime(host, settings)
        or _tmpfs(host)
        or _mounts(host, name, settings)
        or _restart(host)
    )


def _network_mode(host: dict[str, Any], name: str) -> str | None:
    mode = host.get("NetworkMode")
    own_network = f"drover-net-{name[len('drover-') :]}"
    return None if isinstance(mode, str) and mode in {"none", own_network} else "NetworkMode"


def _runtime(host: dict[str, Any], settings: GateSettings) -> str | None:
    if "Runtime" not in host:
        return None
    return (
        None
        if isinstance(host["Runtime"], str) and host["Runtime"] == settings.runtime
        else "Runtime"
    )


def _tmpfs(host: dict[str, Any]) -> str | None:
    if "Tmpfs" not in host:
        return None
    folders = host["Tmpfs"]
    refused = _keys(folders, "Tmpfs", {_TEMP_MOUNT, "/run"})
    if refused is not None:
        return refused
    if not isinstance(folders, dict):
        return "Tmpfs"
    for folder, text in folders.items():
        if not isinstance(text, str) or _TMPFS_OPTIONS.fullmatch(text) is None:
            return "Tmpfs"
        options = text.split(",")
        forbidden = {"suid", "dev"} if folder == _TEMP_MOUNT else {"suid", "dev", "exec"}
        if "nosuid" not in options or "nodev" not in options or forbidden.intersection(options):
            return "Tmpfs"
    return None


def _mounts(host: dict[str, Any], name: str, settings: GateSettings) -> str | None:
    mounts = host.get("Mounts")
    if not isinstance(mounts, list) or len(mounts) != 1 or not isinstance(mounts[0], dict):
        return "Mounts"
    mount = mounts[0]
    return (
        _keys(mount, "Mounts", {"Type", "Source", "Target"})
        or _text(mount, "Type", {"volume"})
        or _text(mount, "Source", {name})
        or _text(mount, "Target", {settings.mount_target})
    )


def _restart(host: dict[str, Any]) -> str | None:
    policy = host.get("RestartPolicy")
    if not isinstance(policy, dict):
        return "RestartPolicy"
    return _keys(policy, "RestartPolicy", {"Name"}) or _text(policy, "Name", {"no"})


def _ipam(root: dict[str, Any]) -> str | None:
    ipam = root.get("IPAM")
    if not isinstance(ipam, dict):
        return "IPAM"
    refused = _keys(ipam, "IPAM", {"Config"})
    config = ipam.get("Config")
    if refused is not None or not isinstance(config, list) or len(config) != 1:
        return refused or "IPAM"
    block = config[0]
    if not isinstance(block, dict):
        return "IPAM"
    return _keys(block, "IPAM", {"Subnet"}) or _named(block, "Subnet", _SMALL_BLOCK)
