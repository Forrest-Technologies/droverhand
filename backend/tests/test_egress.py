"""Offline egress authentication, parsing, policy, and quota proofs."""

from __future__ import annotations

import asyncio
import base64
from typing import cast
from unittest.mock import patch
from uuid import uuid4

import pytest

from drover.egress.directory import EgressDirectory
from drover.egress.head import ProxyRequestHead
from drover.egress.policy import EgressGrant, NetworkPolicy, destination_refusal, host_matches
from drover.egress.proxy import EgressProxy
from drover.egress.settings import BrokerSettings
from drover.egress.tokens import EgressTokens
from drover.egress.usage import EgressUsage
from drover.policy import DEFAULT


class _Writer:
    def __init__(self, *, drain: asyncio.Event | None = None) -> None:
        self.data = bytearray()
        self.closed = False
        self.eof = False
        self._drain = drain

    def write(self, value: bytes) -> None:
        self.data.extend(value)

    async def drain(self) -> None:
        if self._drain is not None:
            await self._drain.wait()

    def can_write_eof(self) -> bool:
        return True

    def write_eof(self) -> None:
        self.eof = True

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def get_extra_info(self, name: str) -> object:
        return ("synthetic", 1) if name == "peername" else None


class _Directory:
    def __init__(self, value: EgressGrant | None) -> None:
        self.value = value
        self.calls = 0

    async def find(self, sandbox: object, token: str) -> EgressGrant | None:
        del sandbox, token
        self.calls += 1
        return self.value


def _proxy(
    directory: _Directory | None = None,
    *,
    usage: EgressUsage | None = None,
) -> EgressProxy:
    return EgressProxy(
        cast("EgressDirectory", directory or _Directory(None)),
        BrokerSettings(idle_seconds=1, revalidate_seconds=1),
        DEFAULT,
        usage,
    )


def test_token_is_exactly_bound_tamper_safe_and_key_rotatable() -> None:
    sandbox, other = uuid4(), uuid4()
    old = b"o" * 32
    current = b"n" * 32
    earlier = EgressTokens([old]).issue(sandbox)
    tokens = EgressTokens([current, old])
    issued = tokens.issue(sandbox)

    assert tokens.verify(sandbox, earlier)
    assert tokens.verify(sandbox, issued)
    assert not tokens.verify(other, issued)
    # The two unused bits in the final character must also be canonical.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    alias = issued[:-1] + alphabet[alphabet.index(issued[-1]) ^ 1]
    assert base64.urlsafe_b64decode(alias + "=") == base64.urlsafe_b64decode(issued + "=")
    assert not tokens.verify(sandbox, alias)
    assert not tokens.verify(sandbox, issued + "=")
    assert not tokens.verify(sandbox, issued[:-1] + ("A" if issued[-1] != "A" else "B"))
    assert not tokens.verify(sandbox, "x" * 1025)
    assert "EgressTokens" in repr(tokens)
    assert current.hex() not in repr(tokens)


def test_proxy_head_requires_basic_sandbox_identity_and_sanitizes_forwarding() -> None:
    sandbox = uuid4()
    login = base64.b64encode(f"sbx-{sandbox}:opaque-token".encode()).decode()
    head = ProxyRequestHead.parse(
        (
            "GET http://example.test/path?q=1 HTTP/1.1\r\n"
            "Host: example.test\r\n"
            f"Proxy-Authorization: Basic {login}\r\n"
            "Proxy-Connection: keep-alive"
        ).encode()
    )
    assert head is not None
    assert head.credentials() == (sandbox, "opaque-token")
    assert head.destination() == ("example.test", 80)
    forwarded = head.forwarded_head("example.test", 80)
    assert forwarded.startswith(b"GET /path?q=1 HTTP/1.1\r\n")
    assert b"Proxy-Authorization" not in forwarded
    assert b"Proxy-Connection" not in forwarded
    assert forwarded.endswith(b"Connection: close\r\n\r\n")

    assert ProxyRequestHead.parse(b"GET /origin HTTP/1.1\r\nHost: example.test") is not None
    origin = ProxyRequestHead.parse(b"GET /origin HTTP/1.1\r\nHost: example.test")
    assert origin is not None and origin.destination() is None
    assert ProxyRequestHead.parse(b"GET http://bad.test/ HTTP/1.1\r\nBad\0: x") is None


def test_host_and_framing_are_unambiguous() -> None:
    duplicate = ProxyRequestHead.parse(
        b"POST http://example.test/ HTTP/1.1\r\nHost: example.test\r\nHost: evil.test"
    )
    mismatch = ProxyRequestHead.parse(b"GET http://example.test/ HTTP/1.1\r\nHost: evil.test")
    malformed = ProxyRequestHead.parse(
        b"GET http://user@example.test/ HTTP/1.1\r\nHost: example.test"
    )
    assert duplicate is not None and duplicate.destination() is None
    assert mismatch is not None and mismatch.destination() is None
    assert malformed is not None and malformed.destination() is None

    for raw in (
        b"POST http://example.test/ HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1",
        b"POST http://example.test/ HTTP/1.1\r\nTransfer-Encoding: chunked",
        b"POST http://example.test/ HTTP/1.1\r\nContent-Length: +1",
        b"POST http://example.test/ HTTP/1.1\r\nConnection: ,",
        b"POST http://example.test/ HTTP/1.1\r\nExpect: 100-continue",
        b"GET http://example.test/ HTTP/1.1\r\nUpgrade: websocket",
        b"POST http://example.test/ HTTP/1.1\r\nConnection: content-length\r\nContent-Length: 1",
    ):
        head = ProxyRequestHead.parse(raw)
        assert head is not None
        with pytest.raises(ValueError):
            head.body_length()


async def test_plain_body_is_exact_and_pipeline_is_not_forwarded() -> None:
    reader = asyncio.StreamReader()
    reader.feed_data(b"BODYGET http://evil.test/ HTTP/1.1\r\n\r\n")
    writer = _Writer()
    sent, complete = await _proxy()._send_body(
        reader,
        cast("asyncio.StreamWriter", writer),
        uuid4(),
        4,
        1024,
    )
    assert complete and sent == 4
    assert writer.data == b"BODY"
    assert await reader.read(3) == b"GET"


async def test_upstream_eof_stops_tunnel_and_revocation_stops_response() -> None:
    sandbox, space = uuid4(), uuid4()
    grant = EgressGrant(space, sandbox, NetworkPolicy("open"))
    directory = _Directory(grant)
    proxy = _proxy(directory)
    client_reader = asyncio.StreamReader()
    upstream_reader = asyncio.StreamReader()
    upstream_reader.feed_data(b"answer")
    upstream_reader.feed_eof()
    client_writer, upstream_writer = _Writer(), _Writer()
    result = await proxy._relay_tunnel(
        client_reader,
        cast("asyncio.StreamWriter", client_writer),
        upstream_reader,
        cast("asyncio.StreamWriter", upstream_writer),
        grant,
        "token",
        "example.test",
        443,
        1024,
    )
    assert result == (0, 6, "ok")
    assert client_writer.data == b"answer"

    directory.value = None
    hanging = asyncio.StreamReader()
    count, outcome = await proxy._relay_response(
        cast("asyncio.StreamWriter", _Writer()),
        hanging,
        grant,
        "token",
        "example.test",
        443,
        1024,
    )
    assert count == 0 and outcome == "revoked"
    assert directory.calls >= 1


async def test_quota_slow_drain_and_failure_peers_are_bounded() -> None:
    sandbox = uuid4()
    reader = asyncio.StreamReader()
    reader.feed_data(b"12345")
    reader.feed_eof()
    writer = _Writer()
    counts = [0, 0]
    proxy = _proxy()
    assert (
        await proxy._copy(reader, cast("asyncio.StreamWriter", writer), sandbox, 5, counts, 0)
        == "limit"
    )
    assert not writer.data

    with pytest.raises(TimeoutError):
        await proxy._drain(cast("asyncio.StreamWriter", _Writer(drain=asyncio.Event())))

    with patch("drover.egress.proxy.time") as clock:
        clock.time.return_value = 59
        for number in range(5000):
            proxy._failed(f"peer-{number}")
        assert len(proxy._failures) == 4096
        assert list(proxy._failures) == [f"peer-{number}" for number in range(904, 5000)]

        clock.time.return_value = 60
        proxy._failed("new-peer")
        assert list(proxy._failures) == ["new-peer"]


def test_allowlist_is_boundary_safe_and_ports_are_enforced() -> None:
    policy = NetworkPolicy("allowlist", ("api.example.test", "*.packages.test")).normalized()
    assert destination_refusal(policy, "api.example.test", 443, frozenset({443})) is None
    assert destination_refusal(policy, "one.packages.test", 443, frozenset({443})) is None
    assert not host_matches(policy.allowed_hosts, "packages.test")
    assert not host_matches(policy.allowed_hosts, "api.example.test.evil.test")
    port = destination_refusal(policy, "api.example.test", 22, frozenset({443}))
    unlisted = destination_refusal(policy, "unlisted.test", 443, frozenset({443}))
    disabled = destination_refusal(NetworkPolicy("off"), "github.com", 443, frozenset({443}))
    assert port is not None and port[0] == "port"
    assert unlisted is not None and unlisted[0] == "not_listed"
    assert disabled is not None and disabled[0] == "network_off"


def test_usage_limits_connections_and_expires_minute_buckets() -> None:
    sandbox = uuid4()
    usage = EgressUsage()
    assert usage.try_open(sandbox, 1)
    assert not usage.try_open(sandbox, 1)
    usage.add_bytes(sandbox, 100, now=60)
    assert usage.bytes_in_last_hour(sandbox, now=60) == 100
    usage.close(sandbox)
    assert usage.bytes_in_last_hour(sandbox, now=60 * 61) == 0
    usage.prune(now=60 * 61)
    assert usage.try_open(sandbox, 1)


def test_settings_reject_unsafe_or_malformed_limits() -> None:
    settings = BrokerSettings.from_environment(
        {"DROVER_EGRESS_PORT": "8081", "DROVER_EGRESS_ALLOWED_PORTS": "80,443"}
    )
    assert settings.allowed_ports == frozenset({80, 443})
    try:
        BrokerSettings.from_environment({"DROVER_EGRESS_ALLOWED_PORTS": "443,nope"})
    except ValueError:
        pass
    else:
        raise AssertionError("Malformed egress ports were accepted.")
    with pytest.raises(ValueError):
        BrokerSettings(revalidate_seconds=61)


@pytest.mark.parametrize(
    "answer",
    [
        "127.0.0.1",
        "169.254.169.254",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b:1::808:808",
        "2002:7f00:1::",
        "2002:a9fe:a9fe::1",
        "::7f00:1",
        "fec0::1",
        "224.0.0.1",
        "ff02::1",
    ],
)
async def test_destination_that_resolves_to_a_private_address_is_never_dialed(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    dialed: list[object] = []

    async def lookup(*_: object, **__: object) -> list[tuple[object, ...]]:
        return [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", (answer, 443))]

    async def dial(*arguments: object, **__: object) -> None:
        dialed.append(arguments)
        raise OSError

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(asyncio, "open_connection", dial)

    assert await _proxy()._connect("service.example", 443) == (None, None, "blocked_address")
    assert dialed == []


@pytest.mark.parametrize("sender", ["client", "upstream"])
async def test_a_tunnel_carrying_one_direction_stays_open_until_both_are_quiet(
    sender: str,
) -> None:
    grant = EgressGrant(uuid4(), uuid4(), NetworkPolicy("open"))
    proxy = _proxy(_Directory(grant))
    client_reader, upstream_reader = asyncio.StreamReader(), asyncio.StreamReader()
    client_writer, upstream_writer = _Writer(), _Writer()
    relay = asyncio.create_task(
        proxy._relay_tunnel(
            client_reader,
            cast("asyncio.StreamWriter", client_writer),
            upstream_reader,
            cast("asyncio.StreamWriter", upstream_writer),
            grant,
            "token",
            "example.test",
            443,
            1024,
        )
    )
    source, target = (
        (client_reader, upstream_writer) if sender == "client" else (upstream_reader, client_writer)
    )
    # Twice the idle limit of traffic, none of it in the other direction.
    for _ in range(5):
        await asyncio.sleep(0.4)
        source.feed_data(b"x")

    assert not relay.done()
    async with asyncio.timeout(5):
        uploaded, downloaded, outcome = await relay
    assert outcome == "idle"
    assert target.data == b"xxxxx"
    assert (uploaded, downloaded) == ((5, 0) if sender == "client" else (0, 5))
