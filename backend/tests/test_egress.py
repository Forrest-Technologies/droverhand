"""Offline egress authentication, parsing, policy, and quota proofs."""

from __future__ import annotations

import base64
from uuid import uuid4

from drover.egress.head import ProxyRequestHead
from drover.egress.policy import NetworkPolicy, destination_refusal, host_matches
from drover.egress.settings import BrokerSettings
from drover.egress.tokens import EgressTokens
from drover.egress.usage import EgressUsage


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
    forwarded = head.forwarded_head()
    assert forwarded.startswith(b"GET /path?q=1 HTTP/1.1\r\n")
    assert b"Proxy-Authorization" not in forwarded
    assert b"Proxy-Connection" not in forwarded
    assert forwarded.endswith(b"Connection: close\r\n\r\n")

    assert ProxyRequestHead.parse(b"GET /origin HTTP/1.1\r\nHost: example.test") is not None
    origin = ProxyRequestHead.parse(b"GET /origin HTTP/1.1\r\nHost: example.test")
    assert origin is not None and origin.destination() is None
    assert ProxyRequestHead.parse(b"GET http://bad.test/ HTTP/1.1\r\nBad\0: x") is None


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
