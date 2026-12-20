"""Forwarded headers are believed from named proxies only, one hop, and never from a client."""

import secrets
from typing import Any
from unittest.mock import create_autospec

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from starlette.types import Message, Receive, Scope, Send

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool
from drover.http import Boundary
from drover.proxies import ProxySettingError, TrustedProxies
from drover.throttle import Limit, RateLimits, RateLimitUnavailable, SharedWindows
from drover.vault import Vault
from drover.voice.calls import _origin

PROXY = "172.30.80.250"


def _app(proxies: TrustedProxies | None, **options: Any) -> FastAPI:
    app = FastAPI()
    app.state.boundary_probe = True
    app.add_middleware(Boundary, proxies=proxies, **options)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def seen(request: Request, path: str) -> dict[str, object]:
        del path
        assert request.client
        return {
            "client": request.client.host,
            "port": request.client.port,
            "scheme": request.url.scheme,
        }

    return app


def _client(app: FastAPI, peer: str = PROXY) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(peer, 4000))
    return httpx.AsyncClient(transport=transport, base_url="http://drover.example.test")


@pytest.mark.parametrize(
    "entry",
    [
        "",
        " 10.0.0.5",
        "proxy.internal",
        "010.0.0.5",
        "10.0.5",
        "0x0a.0.0.5",
        "fe80::1%eth0",
        "[fd00::5]",
        "::ffff:010.0.0.5",
        "10.0.0.0/",
        "10.0.0.0/024",
        "10.0.0.0/33",
        "10.0.0.0/+8",
        "fd00::/129",
        "0.0.0.0/0",
        "10.0.0.0/7",
        "::/0",
        "fd00::/31",
        "10.20.3.4/16",
        "fd00::1/64",
        "::/32",
        "::ffff:0:0/96",
        "::/96",
    ],
)
def test_entries_that_stop_the_server(entry: str) -> None:
    with pytest.raises(ProxySettingError) as refusal:
        TrustedProxies([entry])
    assert "Drover:Proxy:TrustedAddresses" in str(refusal.value)


def test_entries_that_name_a_proxy() -> None:
    proxies = TrustedProxies(
        ["10.0.0.5", "172.30.80.0/24", "10.0.0.0/8", "fd00::5", "2001:db8::/32"]
    )
    for peer in ("10.0.0.5", "172.30.80.250", "10.255.255.255", "fd00::5", "2001:db8:ffff::1"):
        assert proxies.trusts(peer), peer
    # An IPv4 proxy that reaches the server written in IPv6 form is the same proxy.
    assert proxies.trusts("::ffff:172.30.80.250")
    for peer in ("172.30.81.1", "11.0.0.1", "fd00::6", "2001:db9::1", "unix", "", "fd00::5%eth0"):
        assert not proxies.trusts(peer), peer
    assert not TrustedProxies([])
    assert not TrustedProxies([]).trusts("127.0.0.1")


def test_settings_are_read_under_the_previous_names() -> None:
    loaded = TrustedProxies.load(
        {
            "Drover__Proxy__TrustedAddresses__0": PROXY,
            "DROVER__PROXY__TRUSTEDADDRESSES__1": "10.0.1.0/24",
            "Drover__Proxy__Other": "ignored",
        }
    )
    assert loaded.trusts(PROXY) and loaded.trusts("10.0.1.9") and not loaded.trusts("10.0.2.9")
    assert not TrustedProxies.load({"PATH": "/bin"})
    with pytest.raises(ProxySettingError):
        TrustedProxies.load({"Drover__Proxy__TrustedAddresses__0": "10.0.0.0/4"})
    for switch in ("ASPNETCORE_FORWARDEDHEADERS_ENABLED", "ForwardedHeaders_Enabled"):
        with pytest.raises(ProxySettingError):
            TrustedProxies.load({switch: "True"})
        assert not TrustedProxies.load({switch: "false"})


def test_peer_verdicts_stay_bounded() -> None:
    proxies = TrustedProxies([PROXY])
    for index in range(10000):
        assert not proxies.trusts(f"198.51.{index >> 8}.{index & 255}")
    assert len(proxies._verdicts) <= 4096
    assert proxies.trusts(PROXY)


async def test_untrusted_peer_cannot_claim_an_address_or_a_scheme() -> None:
    forged = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}
    for proxies in (None, TrustedProxies([]), TrustedProxies([PROXY])):
        async with _client(_app(proxies), peer="198.51.100.7") as client:
            response = await client.get("/api/x", headers=forged)
        assert response.json() == {"client": "198.51.100.7", "port": 4000, "scheme": "http"}
        assert "strict-transport-security" not in response.headers


@pytest.mark.parametrize(
    ("headers", "client", "port", "scheme"),
    [
        ({}, PROXY, 4000, "http"),
        ({"X-Forwarded-For": "203.0.113.9"}, "203.0.113.9", 0, "http"),
        ({"X-Forwarded-For": "203.0.113.9:5123"}, "203.0.113.9", 5123, "http"),
        ({"X-Forwarded-Proto": "https"}, PROXY, 4000, "https"),
        (
            {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "HTTPS"},
            "203.0.113.9",
            0,
            "https",
        ),
        # Only the hop the proxy itself wrote is believed, never what a client put before it.
        ({"X-Forwarded-For": "1.1.1.1, 2.2.2.2, 203.0.113.9"}, "203.0.113.9", 0, "http"),
        ({"X-Forwarded-For": "1.1.1.1,203.0.113.9 , "}, "203.0.113.9", 0, "http"),
        (
            {"X-Forwarded-For": "1.1.1.1, 203.0.113.9", "X-Forwarded-Proto": "http, https"},
            "203.0.113.9",
            0,
            "https",
        ),
        ({"X-Forwarded-For": "2001:DB8:0::9"}, "2001:db8::9", 0, "http"),
        ({"X-Forwarded-For": "[2001:db8::9]"}, "2001:db8::9", 0, "http"),
        ({"X-Forwarded-For": "[2001:db8::9]:443"}, "2001:db8::9", 443, "http"),
        ({"X-Forwarded-For": '"203.0.113.9"'}, "203.0.113.9", 0, "http"),
        # An address that cannot be read changes nothing, the scheme included.
        ({"X-Forwarded-For": "unknown", "X-Forwarded-Proto": "https"}, PROXY, 4000, "http"),
        (
            {"X-Forwarded-For": "203.0.113.9, nonsense", "X-Forwarded-Proto": "https"},
            PROXY,
            4000,
            "http",
        ),
        ({"X-Forwarded-For": "203.0.113.9:99999"}, PROXY, 4000, "http"),
        ({"X-Forwarded-For": "203.0.113.999"}, PROXY, 4000, "http"),
        ({"X-Forwarded-For": "fe80::1%eth0"}, PROXY, 4000, "http"),
        ({"X-Forwarded-For": "[2001:db8::9"}, PROXY, 4000, "http"),
        (
            {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "ht tp"},
            "203.0.113.9",
            0,
            "http",
        ),
        (
            {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "1https"},
            "203.0.113.9",
            0,
            "http",
        ),
        # The forwarded host is never read.
        (
            {"X-Forwarded-Host": "evil.example.test", "Forwarded": "for=9.9.9.9;proto=https"},
            PROXY,
            4000,
            "http",
        ),
    ],
)
async def test_trusted_peer_is_believed_for_one_hop(
    headers: dict[str, str], client: str, port: int, scheme: str
) -> None:
    for entry in (PROXY, "172.30.80.0/24"):
        async with _client(_app(TrustedProxies([entry]))) as http:
            response = await http.get("/api/x", headers=headers)
        assert response.json() == {"client": client, "port": port, "scheme": scheme}
        assert ("strict-transport-security" in response.headers) == (scheme == "https")
        assert str(response.request.url).startswith("http://drover.example.test/")


async def test_repeated_header_lines_read_as_one_list() -> None:
    lines = [
        ("x-forwarded-for", "1.1.1.1"),
        ("x-forwarded-for", "203.0.113.9"),
        ("x-forwarded-for", " "),
    ]
    async with _client(_app(TrustedProxies([PROXY]))) as client:
        response = await client.get("/api/x", headers=lines)
    assert response.json()["client"] == "203.0.113.9"


async def test_ipv6_proxy_and_mapped_ipv4_proxy() -> None:
    headers = {"X-Forwarded-For": "2001:db8::9", "X-Forwarded-Proto": "https"}
    for entry, peer in (
        ("fd00::5", "fd00::5"),
        ("fd00::/64", "fd00::77"),
        (PROXY, "::ffff:" + PROXY),
    ):
        async with _client(_app(TrustedProxies([entry])), peer=peer) as client:
            assert (await client.get("/api/x", headers=headers)).json() == {
                "client": "2001:db8::9",
                "port": 0,
                "scheme": "https",
            }
    async with _client(_app(TrustedProxies(["fd00::/64"])), peer="fd00:0:0:1::77") as client:
        assert (await client.get("/api/x", headers=headers)).json()["client"] == "fd00:0:0:1::77"


async def test_one_person_cannot_spend_everyones_sign_in_allowance() -> None:
    app = _app(TrustedProxies([PROXY]))
    async with _client(app) as client:
        attacker = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}
        victim = {"X-Forwarded-For": "198.51.100.7", "X-Forwarded-Proto": "https"}
        for _ in range(10):
            assert (await client.post("/api/sign-in", headers=attacker)).status_code == 200
        refused = await client.post("/api/sign-in", headers=attacker)
        assert refused.status_code == 429 and not refused.content
        assert (await client.post("/api/connector/refresh", headers=attacker)).status_code == 429
        for path in ("/api/native/refresh", "/api/sign-in", "/api/connector/pair"):
            assert (await client.post(path, headers=victim)).status_code == 200
        # Naming another address in front of the proxy's own hop moves no one to a fresh window.
        dodge = {"X-Forwarded-For": "8.8.8.8, 203.0.113.9"}
        assert (await client.post("/api/sign-in", headers=dodge)).status_code == 429
    # Without the proxy named, the same traffic shares the proxy's address, as it always did.
    async with _client(_app(None)) as client:
        for _ in range(10):
            await client.post("/api/sign-in", headers=attacker)
        assert (await client.post("/api/native/refresh", headers=victim)).status_code == 200


async def test_native_refresh_has_a_separate_allowance() -> None:
    options = {"limits": RateLimits(sign_in=Limit(1)), "max_native_refreshes": 2}
    async with _client(_app(None, **options)) as client:
        assert (await client.post("/api/sign-in")).status_code == 200
        assert (await client.post("/api/sign-in")).status_code == 429
        assert (await client.post("/api/native/refresh")).status_code == 200
        assert (await client.post("/api/native/refresh")).status_code == 200
        assert (await client.post("/api/native/refresh")).status_code == 429


async def test_limits_keep_the_previous_partitions() -> None:
    limits = RateLimits(sign_in=Limit(2), routine_call=Limit(3))
    attempt = "00000000-0000-0000-0000-000000000001"
    async with _client(
        _app(None, limits=limits, max_call_bytes=1024), peer="198.51.100.7"
    ) as client:
        # The provider's return address spends the sign-in allowance of its address.
        assert (await client.get(f"/api/model-sign-in/return/{attempt}")).status_code == 200
        assert (await client.post("/api/sign-in")).status_code == 200
        assert (await client.get(f"/api/model-sign-in/return/{attempt}/")).status_code == 429
        assert (await client.post("/api/password-reset")).status_code == 429
        # Routes that only share the account body limit are not counted as sign-ins.
        for path in ("/api/push/device/test", "/api/sign-out"):
            assert (await client.post(path)).status_code == 200
        assert (await client.get("/api/setup")).status_code == 200
        # Routine calls have an allowance of their own, across every routine.
        for key in ("one", "two", "three"):
            assert (await client.post(f"/api/calls/{key}", content=b"{}")).status_code == 200
        refused = await client.post("/api/calls/one", content=b"{}")
        assert refused.status_code == 404 and not refused.content
        assert refused.headers["cache-control"] == "no-store"
        assert "retry-after" not in refused.headers
    async with _client(
        _app(None, limits=limits, max_call_bytes=1024), peer="198.51.100.8"
    ) as client:
        assert (await client.post("/api/calls/one", content=b"{}")).status_code == 200


async def test_preview_origin_behind_a_tls_terminating_proxy() -> None:
    host = {"Host": "preview.example.test"}
    options = {"preview_origin": "https://preview.example.test"}
    async with _client(_app(TrustedProxies([PROXY]), **options)) as client:
        secure = await client.get(
            "/preview/file?grant=g", headers=host | {"X-Forwarded-Proto": "https"}
        )
        assert secure.status_code == 200 and secure.json()["scheme"] == "https"
        assert (await client.get("/preview/file?grant=g", headers=host)).status_code == 404
    async with _client(_app(TrustedProxies([PROXY]), **options), peer="198.51.100.7") as client:
        forged = await client.get(
            "/preview/file?grant=g", headers=host | {"X-Forwarded-Proto": "https"}
        )
        assert forged.status_code == 404


@pytest.mark.parametrize(
    ("peer", "proto", "scheme", "client"),
    [
        (PROXY, "https", "wss", "203.0.113.9"),
        (PROXY, "http", "ws", "203.0.113.9"),
        (PROXY, "wss", "ws", "203.0.113.9"),
        ("198.51.100.7", "https", "ws", "198.51.100.7"),
    ],
)
async def test_sockets_see_the_same_address_and_scheme(
    peer: str, proto: str, scheme: str, client: str
) -> None:
    seen: dict[str, object] = {}

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.update(scheme=scope["scheme"], client=scope["client"][0])

    async def receive() -> Message:
        raise AssertionError

    async def send(message: Message) -> None:
        raise AssertionError

    scope: Scope = {
        "type": "websocket",
        "scheme": "ws",
        "path": "/api/connector/cellular/v1/call",
        "client": (peer, 4000),
        "headers": [(b"x-forwarded-for", b"203.0.113.9"), (b"x-forwarded-proto", proto.encode())],
    }
    await Boundary(inner, proxies=TrustedProxies([PROXY]))(scope, receive, send)
    assert seen == {"scheme": scheme, "client": client}


async def test_scheme_checks_pass_only_behind_a_trusted_tls_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DROVER_PUBLIC_URL", raising=False)
    pool = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(
        pool,
        Tickets([Fernet.generate_key()]),
        vault=Vault([secrets.token_bytes(32)]),
        proxies=TrustedProxies([PROXY]),
    )

    @app.get("/origin")
    async def origin(request: Request) -> dict[str, str]:
        _origin(request.headers.get("origin"), request.url.scheme, request.url.netloc)
        return {"scheme": request.url.scheme}

    offer = "/api/connector/cellular/v1/offer"
    browser = {"Origin": "https://drover.example.test"}
    secure = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}
    async with _client(app) as client:
        # The cellular bridge needs HTTPS. Behind the proxy it gets as far as asking who calls.
        assert (await client.get(offer, headers=secure)).status_code == 401
        assert (await client.get(offer)).status_code == 403
        assert (await client.get(offer, headers={"X-Forwarded-Proto": "http"})).status_code == 403
        # A live call's Origin is compared with the scheme people actually use.
        assert (await client.get("/origin", headers=browser | secure)).json() == {"scheme": "https"}
        assert (await client.get("/origin", headers=browser)).status_code == 403
    async with _client(app, peer="198.51.100.7") as client:
        assert (await client.get(offer, headers=secure)).status_code == 403
        assert (await client.get("/origin", headers=browser | secure)).status_code == 403


async def test_unavailable_limiter_refuses_setup_and_bounds_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def unavailable(self: SharedWindows, key: object) -> bool:
        raise RateLimitUnavailable

    monkeypatch.setattr(SharedWindows, "permit", unavailable)
    app = _app(
        None,
        rate_limit_pool=create_autospec(DatabasePool, instance=True),
        limits=RateLimits(sign_in=Limit(1)),
    )
    async with _client(app) as client:
        for path in ("/api/setup", "/api/connector/pair"):
            assert (await client.post(path)).status_code == 429
        assert (await client.post("/api/sign-in")).status_code == 200
        assert (await client.post("/api/sign-in")).status_code == 429
