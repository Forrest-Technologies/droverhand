import pytest

from drover.engine_gate.protocol import GateHead
from drover.engine_gate.settings import GateAddresses, GateSettings, split_endpoint


@pytest.mark.parametrize(
    "raw",
    [
        b"GET / HTTP/2\r\n\r\n",
        b"GET http://engine/_ping HTTP/1.1\r\n\r\n",
        b"GET / HTTP/1.1\n\n",
        b"GET / HTTP/1.1\r\n folded\r\n\r\n",
        b"GET / HTTP/1.1\r\nBad : value\r\n\r\n",
        b"GET / HTTP/1.1\r\nX: a\x00b\r\n\r\n",
        b"POST / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\n",
        b"POST / HTTP/1.1\r\nContent-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n",
        b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n",
    ],
)
def test_ambiguous_or_unsupported_heads_are_refused(raw: bytes) -> None:
    assert GateHead.parse(raw) is None


def test_head_preserves_target_and_removes_hop_headers() -> None:
    head = GateHead.parse(
        b"GET /v1.45/_ping?x=1 HTTP/1.1\r\n"
        b"Host: engine\r\nConnection: keep-alive\r\nProxy-A: b\r\nX-Test: yes\r\n\r\n"
    )

    assert head is not None
    assert head.path == "/v1.45/_ping"
    assert head.query == "x=1"
    forwarded = head.forwarded(False)
    assert forwarded.startswith(b"GET /v1.45/_ping?x=1 HTTP/1.1\r\n")
    assert b"Connection: close\r\n" in forwarded
    assert b"keep-alive" not in forwarded
    assert b"Proxy-A" not in forwarded
    assert b"X-Test: yes" in forwarded


def test_settings_match_existing_environment_rules() -> None:
    values = {
        "DROVER_GATE_IMAGES": " image:a, image:b ",
        "DROVER_GATE_RUNTIME": " runsc ",
        "DROVER_GATE_USERS": "alice,bob",
        "DROVER_GATE_MAX_MEMORY_MB": "64",
        "DROVER_GATE_MAX_CPUS": "3",
        "DROVER_GATE_MAX_PIDS": "50",
        "DROVER_GATE_ALLOW_FROM": "server,worker",
        "DROVER_GATE_PORT": "42375",
        "DROVER_GATE_UPSTREAM": "proxy:1234",
    }
    settings = GateSettings.from_environment(values.get)
    addresses = GateAddresses.from_environment(values.get)

    assert settings.images == ("image:a", "image:b")
    assert settings.runtime == "runsc"
    assert settings.users == ("alice", "bob")
    assert settings.max_memory_bytes == 64 * 1024 * 1024
    assert settings.max_nano_cpus == 3_000_000_000
    assert settings.max_pids == 50
    assert addresses.names == ("server", "worker")
    assert addresses.port == 42375
    assert split_endpoint(addresses.upstream) == ("proxy", 1234)


def test_empty_caller_list_fails_closed() -> None:
    addresses = GateAddresses.from_environment(
        {"DROVER_GATE_ALLOW_FROM": "", "DROVER_GATE_UPSTREAM": ""}.get
    )

    assert addresses.names == ()
    with pytest.raises(ValueError):
        split_endpoint(addresses.upstream)


def test_resource_limits_cannot_overflow_int64() -> None:
    settings = GateSettings.from_environment(
        {
            "DROVER_GATE_MAX_MEMORY_MB": str(2**63 - 1),
            "DROVER_GATE_MAX_CPUS": str(2**63 - 1),
            "DROVER_GATE_MAX_PIDS": str(2**63),
        }.get
    )

    assert settings.max_memory_bytes == GateSettings().max_memory_bytes
    assert settings.max_nano_cpus == GateSettings().max_nano_cpus
    assert settings.max_pids == GateSettings().max_pids


@pytest.mark.parametrize("endpoint", ["proxy", "proxy:0", "proxy:65536", ":123"])
def test_invalid_upstream_is_rejected(endpoint: str) -> None:
    with pytest.raises((ValueError, TypeError)):
        split_endpoint(endpoint)
