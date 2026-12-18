import copy
import json
from collections.abc import Callable
from typing import Any

import pytest

from drover.engine_gate import bodies
from drover.engine_gate.settings import GateSettings

NAME = "drover-" + "a" * 32
NETWORK = "drover-net-" + "a" * 32
SETTINGS = GateSettings(images=("image:test",))


def encoded(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def container() -> dict[str, Any]:
    return {
        "Image": "image:test",
        "User": "user",
        "Cmd": ["sleep", "1"],
        "Env": ["A=b"],
        "Labels": {"drover.managed": "true"},
        "HostConfig": {
            "Memory": 1024,
            "MemorySwap": 1024,
            "NanoCpus": 1_000_000_000,
            "PidsLimit": 32,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "ReadonlyRootfs": True,
            "NetworkMode": "none",
            "Init": True,
            "Privileged": False,
            "Tmpfs": {
                "/tmp": "rw,exec,nosuid,nodev",  # noqa: S108 - Docker mount fixture.
                "/run": "rw,noexec,nosuid,nodev",
            },
            "Mounts": [{"Type": "volume", "Source": NAME, "Target": "/home/user"}],
            "RestartPolicy": {"Name": "no"},
        },
    }


def exec_body() -> dict[str, Any]:
    return {
        "AttachStdin": True,
        "AttachStdout": True,
        "AttachStderr": True,
        "Tty": False,
        "WorkingDir": "/home/user/work",
        "Env": ["A=b"],
        "Cmd": ["bash", "-c", "ls"],
    }


def mutate(change: Callable[[dict[str, Any]], None]) -> bytes:
    value = copy.deepcopy(container())
    change(value)
    return encoded(value)


def test_adapter_body_shapes_are_allowed() -> None:
    assert bodies.container_create(encoded(container()), NAME, SETTINGS) is None
    assert bodies.exec_create(encoded(exec_body()), SETTINGS) is None
    assert bodies.volume_create(encoded({"Name": NAME, "Labels": {"drover.x": "y"}})) is None
    assert (
        bodies.network_create(
            encoded(
                {
                    "Name": NETWORK,
                    "Driver": "bridge",
                    "Internal": True,
                    "Labels": {"drover.managed": "true"},
                    "IPAM": {"Config": [{"Subnet": "10.213.4.8/29"}]},
                }
            )
        )
        is None
    )
    assert (
        bodies.network_connect(
            encoded(
                {
                    "Container": "b" * 64,
                    "EndpointConfig": {"Aliases": ["drover-egress"]},
                }
            ),
            SETTINGS,
        )
        is None
    )
    assert bodies.network_disconnect(encoded({"Container": NAME, "Force": True})) is None


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["HostConfig"].update({"Privileged": True}),
        lambda body: body["HostConfig"].update({"CapAdd": ["SYS_ADMIN"]}),
        lambda body: body["HostConfig"].update({"CapDrop": []}),
        lambda body: body["HostConfig"].update({"SecurityOpt": ["seccomp=unconfined"]}),
        lambda body: body["HostConfig"].update({"ReadonlyRootfs": False}),
        lambda body: body["HostConfig"].update({"NetworkMode": "host"}),
        lambda body: body["HostConfig"].update({"Runtime": "runc"}),
        lambda body: body.update({"User": "root"}),
        lambda body: body.update({"Image": "alpine"}),
        lambda body: body["HostConfig"].update({"Binds": ["/:/host"]}),
        lambda body: body["HostConfig"]["Mounts"][0].update({"Type": "bind"}),
        lambda body: body["HostConfig"].update({"Memory": 0}),
        lambda body: body["HostConfig"].update({"NanoCpus": 50_000_000_000}),
        lambda body: body["HostConfig"].update({"PidsLimit": -1}),
        lambda body: body["HostConfig"].update({"RestartPolicy": {"Name": "always"}}),
        lambda body: body["Labels"].update({"com.docker.compose.project": "x"}),
    ],
)
def test_container_privilege_or_boundary_expansion_is_refused(
    change: Callable[[dict[str, Any]], None],
) -> None:
    assert bodies.container_create(mutate(change), NAME, SETTINGS) is not None


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b'{"Image":"x",}',
        b'{"Image":"x","Image":"y"}',
        (b'{"a":' * 20) + b"1" + (b"}" * 20),
    ],
)
def test_malformed_duplicate_or_deep_json_is_refused(raw: bytes) -> None:
    assert bodies.container_create(raw, NAME, SETTINGS) is not None


def test_exec_refuses_privilege_unknown_keys_and_wrong_users() -> None:
    value = exec_body()
    value["Privileged"] = True
    assert bodies.exec_create(encoded(value), SETTINGS) == "Privileged"
    value = exec_body()
    value["Entrypoint"] = ["sh"]
    assert bodies.exec_create(encoded(value), SETTINGS) is not None
    for user in ("root", "0", "0:0", "nobody", ""):
        value = exec_body()
        value["User"] = user
        assert bodies.exec_create(encoded(value), SETTINGS) == "User"


def test_exec_refuses_null_folder_and_counts_utf16_units() -> None:
    value = exec_body()
    value["WorkingDir"] = None
    assert bodies.exec_create(encoded(value), SETTINGS) == "WorkingDir"

    value = exec_body()
    value["Cmd"] = ["😀" * 32_769]
    assert bodies.exec_create(encoded(value), SETTINGS) == "Cmd"


def test_json_requires_plain_utf8_without_bom_and_fails_closed_on_recursion() -> None:
    plain = encoded(container())
    assert bodies.container_create(b"\xef\xbb\xbf" + plain, NAME, SETTINGS) == "not_json"
    assert bodies.container_create(plain.decode().encode("utf-16"), NAME, SETTINGS) == "not_json"
    assert bodies.container_create(b'\xff{"Image":"x"}', NAME, SETTINGS) == "not_json"

    deeply_nested = (b'{"a":' * 2_000) + b"1" + (b"}" * 2_000)
    assert bodies.container_create(deeply_nested, NAME, SETTINGS) == "not_json"


@pytest.mark.parametrize("network_mode", [1, None, [], {}])
def test_non_string_network_mode_is_refused_without_throwing(network_mode: object) -> None:
    assert (
        bodies.container_create(
            mutate(lambda body: body["HostConfig"].update({"NetworkMode": network_mode})),
            NAME,
            SETTINGS,
        )
        == "NetworkMode"
    )


def test_network_volume_and_alias_expansions_are_refused() -> None:
    assert bodies.volume_create(encoded({"Name": "data"})) is not None
    assert (
        bodies.network_create(
            encoded(
                {
                    "Name": NETWORK,
                    "Driver": "host",
                    "Internal": True,
                    "Labels": {"drover.x": "y"},
                    "IPAM": {"Config": [{"Subnet": "10.0.0.0/8"}]},
                }
            )
        )
        is not None
    )
    assert (
        bodies.network_connect(
            encoded(
                {
                    "Container": "b" * 64,
                    "EndpointConfig": {"Aliases": ["kubernetes"]},
                }
            ),
            SETTINGS,
        )
        == "Aliases"
    )
    assert (
        bodies.network_connect(
            encoded({"Container": "b" * 64, "EndpointConfig": {"Aliases": []}}),
            SETTINGS,
        )
        == "Aliases"
    )
