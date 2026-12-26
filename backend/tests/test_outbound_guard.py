"""The private-address rule holds on the address a request really connects to."""

import ast
import ipaddress
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from drover.policy import DEFAULT
from drover.providers import transport
from drover.providers.transport import OutboundBlockedError, SecureTransport
from drover.worker.web import fetch

ROOT = Path(__file__).parents[1] / "drover"

# Every one of these names the loopback listener, or would if the platform's
# resolver or the URL library were left to interpret it.
_LOOPBACK_SPELLINGS = (
    "127.0.0.1",
    "\u2460\u2461\u2466.0.0.1",  # circled digits
    "127\u30020\u30020\u30021",  # ideographic full stops
    "\uff11\uff12\uff17.\uff10.\uff10.\uff11",  # fullwidth digits
    "127\uff0e0\uff0e0\uff0e1",  # fullwidth full stops
    "2130706433",
    "0x7f000001",
    "0x7f.1",
    "0177.0.0.1",
    "127.1",
    "127.0.0.1.",
    "localhost",
    "localhost.",
    "LOCALHOST",
    "\u24dbocalhost",  # circled letter that normalizes to "l"
    "[::1]",
    "[::ffff:127.0.0.1]",
    "[::ffff:7f00:1]",
    "[::127.0.0.1]",
    "[0:0:0:0:0:0:0:1]",
)

_REFUSED_LITERALS = (
    "127.0.0.1",
    "10.0.0.1",
    "100.64.0.1",
    "169.254.169.254",
    "172.16.0.1",
    "192.168.1.1",
    "198.18.0.1",
    "0.0.0.0",  # noqa: S104 - a destination under test, not a bind address
    "224.0.0.1",
    "239.255.255.250",
    "255.255.255.255",
    "::",
    "::1",
    "::7f00:1",
    "::ffff:8.8.8.8",
    "::ffff:127.0.0.1",
    "fe80::1",
    "fc00::1",
    "fec0::1",
    "ff02::1",
    "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b:1::808:808",
    "2002:7f00:1::",
    "2002:a9fe:a9fe::1",
    "2002:e000:1::1",
)

_PUBLIC_LITERALS = (
    "8.8.8.8",
    "93.184.216.34",
    "2606:4700:4700::1111",
    "64:ff9b::808:808",
    "2002:808:808::1",
)


@asynccontextmanager
async def _listener(host: str = "127.0.0.1") -> AsyncIterator[tuple[int, list[str]]]:
    reached: list[str] = []

    async def answer(request: web.Request) -> web.Response:
        reached.append(request.path)
        return web.json_response({"secret": "internal"})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, 0)
    await site.start()
    try:
        port = runner.addresses[0][1]
        assert isinstance(port, int)
        yield port, reached
    finally:
        await runner.cleanup()


@pytest.mark.parametrize("value", _REFUSED_LITERALS)
def test_refused_addresses(value: str) -> None:
    assert transport.is_refused_address(value)


@pytest.mark.parametrize("value", _PUBLIC_LITERALS)
def test_public_addresses(value: str) -> None:
    assert not transport.is_refused_address(value)


_OWN_SERVER_LITERALS = (
    "10.0.0.0",
    "10.255.255.255",
    "172.16.0.0",
    "172.31.255.255",
    "192.168.0.0",
    "192.168.255.255",
    "100.64.0.0",
    "100.127.255.255",
    "fc00::",
    "fd7a:115c:a1e0::1",
    "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
)

_CARRIED = ("10.0.0.1", "192.168.1.1", "100.64.0.1", "100.100.100.200", "169.254.169.254")

_NEVER_AN_OWN_SERVER = (
    "169.254.0.1",
    "169.254.169.254",
    "169.254.255.255",
    "192.0.0.192",
    "127.0.0.1",
    "0.0.0.0",  # noqa: S104 - a destination under test, not a bind address
    "198.18.0.1",
    "224.0.0.1",
    "240.0.0.1",
    "255.255.255.255",
    "::",
    "::1",
    "fe80::1",
    "febf::1",
    "fec0::1",
    "ff02::1",
    "64:ff9b:1::808:808",
    # The machine credentials of a cloud, also as an address with a zone.
    "100.100.100.200",
    "fd00:ec2::254",
    "fd00:ec2::254%1",
    "fd20:ce::254",
    # Every IPv6 form that carries an IPv4 address.
    *(f"::ffff:{value}" for value in _CARRIED),
    *(f"::{value}" for value in _CARRIED),
    *(f"64:ff9b::{value}" for value in _CARRIED),
    *(
        str(ipaddress.IPv6Address((0x2002 << 112) | (int(ipaddress.IPv4Address(value)) << 80)))
        for value in _CARRIED
    ),
)


@pytest.mark.parametrize("value", _OWN_SERVER_LITERALS)
def test_own_server_may_have_a_private_address(value: str) -> None:
    assert not transport.is_refused_own_server(value)
    # The rule of every other request is as it was.
    assert transport.is_refused_address(value)
    host = f"[{value}]" if ":" in value else value
    transport.outbound_host(f"https://{host}", allow_private_network=False, own_server=True)
    with pytest.raises(OutboundBlockedError):
        transport.outbound_host(f"https://{host}", allow_private_network=False)


@pytest.mark.parametrize("value", _NEVER_AN_OWN_SERVER)
def test_own_server_is_never_at_these_addresses(value: str) -> None:
    assert transport.is_refused_own_server(value)
    family = socket.AF_INET6 if ":" in value else socket.AF_INET
    with pytest.raises(OutboundBlockedError):
        transport._own_server_socket((family, socket.SOCK_STREAM, 0, "", (value, 443)))


@pytest.mark.parametrize(
    "value", (*_PUBLIC_LITERALS, "172.15.255.255", "172.32.0.0", "100.128.0.0")
)
def test_own_server_may_have_a_public_address(value: str) -> None:
    assert not transport.is_refused_own_server(value)


@pytest.mark.parametrize("host", _LOOPBACK_SPELLINGS)
async def test_own_server_connector_never_reaches_loopback(host: str) -> None:
    async with (
        _listener() as (port, reached),
        aiohttp.ClientSession(
            connector=transport.guarded_connector(False, own_server=True)
        ) as session,
    ):
        with pytest.raises((aiohttp.ClientError, ValueError, OSError)):
            await session.get(f"http://{host}:{port}/")
    assert reached == []


async def test_own_server_is_judged_by_the_address_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name on a home network can have a link-local address beside its private one."""

    async def resolve(*_: object) -> list[tuple[str, int, int]]:
        return [("169.254.1.1", port, socket.AF_INET), ("127.0.0.1", port, socket.AF_INET)]

    async with _listener() as (port, reached):
        monkeypatch.setattr(transport, "_resolve", resolve)
        # Loopback stands in for the private address, which a test machine may not have.
        monkeypatch.setattr(transport, "_OWN_SERVER", (ipaddress.IPv4Network("127.0.0.0/8"),))
        async with (
            aiohttp.ClientSession(
                connector=transport.guarded_connector(False, own_server=True)
            ) as session,
            session.get(f"http://server.test:{port}/") as answer,
        ):
            assert answer.status == 200
        async with aiohttp.ClientSession(connector=transport.guarded_connector(False)) as session:
            with pytest.raises(aiohttp.ClientError):
                await session.get(f"http://server.test:{port}/")
    assert reached == ["/"]


def test_only_the_connector_program_may_use_the_wider_rule() -> None:
    """The server's own requests must never get it."""
    users = {
        str(path.relative_to(ROOT)).replace("\\", "/")
        for path in ROOT.rglob("*.py")
        if "own_server" in path.read_text(encoding="utf-8")
    }
    assert users == {"providers/transport.py", "connector_cli/api.py"}


@pytest.mark.parametrize("host", _LOOPBACK_SPELLINGS)
async def test_no_spelling_of_loopback_reaches_the_listener(host: str) -> None:
    async with _listener() as (port, reached):
        with pytest.raises((aiohttp.ClientError, ValueError, OSError)):
            async with SecureTransport(
                f"http://{host}:{port}/v1", allow_private_network=False, timeout_seconds=5
            ) as client:
                await client.request_json("POST", "/probe", body={})
        assert reached == []


@pytest.mark.parametrize("host", _LOOPBACK_SPELLINGS)
async def test_connector_checks_the_address_it_connects_to(host: str) -> None:
    # No URL validation here at all: the connector alone must hold the rule.
    async with (
        _listener() as (port, reached),
        aiohttp.ClientSession(
            connector=transport.guarded_connector(False),
            timeout=aiohttp.ClientTimeout(total=5),
            trust_env=False,
        ) as session,
    ):
        with pytest.raises((aiohttp.ClientError, OSError)):
            async with session.get(f"http://{host}:{port}/probe", allow_redirects=True):
                pass
        assert reached == []


async def test_connector_reports_the_refusal_for_an_address_literal() -> None:
    async with (
        _listener() as (port, reached),
        aiohttp.ClientSession(connector=transport.guarded_connector(False)) as session,
    ):
        with pytest.raises(aiohttp.ClientConnectorError) as caught:
            await session.get(f"http://\u2460\u2461\u2466.0.0.1:{port}/")
        assert isinstance(caught.value.os_error, OutboundBlockedError)
        assert reached == []


async def test_connector_follows_no_redirect_to_a_refused_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 127.0.0.1 stands in for a public site; every other address keeps the real rule.
    real = transport.is_refused_address
    monkeypatch.setattr(
        transport, "is_refused_address", lambda value: str(value) != "127.0.0.1" and real(value)
    )
    async with _listener("127.0.0.2") as (inner_port, reached):

        async def bounce(request: web.Request) -> web.Response:
            raise web.HTTPFound(f"http://{request.query['to']}:{inner_port}/inner")

        app = web.Application()
        app.router.add_get("/", bounce)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        outer_port = runner.addresses[0][1]
        try:
            for target in (
                "127.0.0.2",
                "\u2460\u2461\u2466.0.0.2",
                "127\u30020\u30020\u30022",
                "2130706434",
                "[::ffff:127.0.0.2]",
            ):
                async with aiohttp.ClientSession(
                    connector=transport.guarded_connector(False),
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as session:
                    with pytest.raises((aiohttp.ClientError, OSError)):
                        async with session.get(
                            f"http://127.0.0.1:{outer_port}/", params={"to": target}
                        ):
                            pass
                found = await fetch(f"http://127.0.0.1:{outer_port}/?to={target}", DEFAULT)
                assert found.is_error
        finally:
            await runner.cleanup()
        assert reached == []


async def test_private_network_permission_still_connects() -> None:
    async with _listener() as (port, reached):
        async with SecureTransport(
            f"http://127.0.0.1:{port}/v1", allow_private_network=True
        ) as client:
            assert (await client.request_json("POST", "/probe", body={})).status == 200
        async with (
            aiohttp.ClientSession(connector=transport.guarded_connector(True)) as session,
            session.get(f"http://localhost:{port}/named") as response,
        ):
            assert response.status == 200
        assert reached == ["/v1/probe", "/named"]


async def test_web_fetch_reaches_no_spelling_of_loopback() -> None:
    async with _listener() as (port, reached):
        for host in _LOOPBACK_SPELLINGS:
            assert (await fetch(f"http://{host}:{port}/page", DEFAULT)).is_error, host
        assert reached == []


async def test_guard_adds_no_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    lookups: list[str] = []

    async def one(host: str, port: int, family: socket.AddressFamily) -> list[tuple[str, int, int]]:
        del family
        lookups.append(host)
        return [("127.0.0.1", port, socket.AF_INET)]

    monkeypatch.setattr(transport, "_resolve", one)
    async with (
        _listener() as (port, reached),
        aiohttp.ClientSession(connector=transport.guarded_connector(True)) as session,
    ):
        for _ in range(3):
            async with session.get(f"http://service.test:{port}/") as response:
                assert response.status == 200
        async with session.get(f"http://127.0.0.1:{port}/") as response:
            assert response.status == 200
    assert lookups == ["service.test"]
    assert len(reached) == 4


@pytest.mark.parametrize(
    "url",
    [
        "http://\u2460\u2461\u2466.0.0.1/",
        "http://127\u30020\u30020\u30021/",
        "http://\u2460\u2465\u2468.\u2461\u2464\u2463.\u2460\u2465\u2468.\u2461\u2464\u2463/",
        "http://\uff18.\uff18.\uff18.\uff18/",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "http://127.0.0.1./",
        "http://8.8.8.8./",
        "http://[fe80::1%25eth0]/",
        "http://[::1/",
        "http:///path",
    ],
)
@pytest.mark.parametrize("allow_private_network", [False, True])
def test_ambiguous_hosts_are_invalid(url: str, allow_private_network: bool) -> None:
    with pytest.raises(ValueError, match=r".") as caught:
        transport.outbound_host(url, allow_private_network=allow_private_network)
    assert not isinstance(caught.value, OutboundBlockedError)


@pytest.mark.parametrize("value", _REFUSED_LITERALS)
def test_refused_literals_are_blocked_at_validation(value: str) -> None:
    host = f"[{value}]" if ":" in value else value
    with pytest.raises(OutboundBlockedError):
        transport.outbound_host(f"https://{host}/v1", allow_private_network=False)
    assert transport.outbound_host(f"https://{host}/v1", allow_private_network=True)
    assert transport.private_literal(f"https://{host}/v1")


def test_names_and_public_literals_pass_validation() -> None:
    assert transport.outbound_host("https://Example.COM/v1", allow_private_network=False) == (
        "example.com"
    )
    assert transport.outbound_host("https://b\u00fccher.example/", allow_private_network=False) == (
        "xn--bcher-kva.example"
    )
    assert transport.outbound_host("https://example.com./", allow_private_network=False) == (
        "example.com."
    )
    assert transport.outbound_host("https://8.8.8.8/", allow_private_network=False) == "8.8.8.8"
    assert not transport.private_literal("https://8.8.8.8/")
    assert not transport.private_literal("https://localhost/")


def test_every_outbound_session_uses_the_guarded_connector() -> None:
    # No client is exempt. A raw stream is allowed only where it is listed with its reason.
    operator_only: set[str] = set()
    raw_streams = {
        # The engine's exec upgrade to the gate the operator configured.
        "sandboxes/docker_adapter.py",
        # The gate's one upstream, the socket proxy the operator configured.
        "engine_gate/__main__.py",
        # The sandbox egress proxy: connects to an address it resolved and judged itself.
        "egress/proxy.py",
    }
    violations = []
    for path in sorted(ROOT.rglob("*.py")):
        local = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = ast.unparse(node.func)
            if name.endswith(("TCPConnector", "UnixConnector", "NamedPipeConnector")):
                if local != "providers/transport.py":
                    violations.append(f"{local}:{node.lineno} builds its own connector")
            elif name.endswith("ClientSession") and local not in operator_only:
                connector = next(
                    (item.value for item in node.keywords if item.arg == "connector"), None
                )
                if connector is None or "guarded_connector" not in ast.unparse(connector):
                    violations.append(f"{local}:{node.lineno} opens an unguarded session")
            elif name in {"aiohttp.request", "urllib.request.urlopen", "urlopen"}:
                violations.append(f"{local}:{node.lineno} makes an unguarded request")
            elif name.endswith((".open_connection", ".create_connection")) and (
                local not in raw_streams and "asyncio" in name
            ):
                violations.append(f"{local}:{node.lineno} opens a raw stream")
    assert not violations, violations


_DISGUISED = (
    "\u2460\u2461\u2466.0.0.1",
    "127\u30020\u30020\u30021",
    "\u2460\u2465\u2468.\u2461\u2464\u2463.\u2460\u2465\u2468.\u2461\u2464\u2463",
    "2130706433",
    "0x7f.1",
    "127.1",
    "127.0.0.1.",
)


@pytest.mark.parametrize("host", _DISGUISED)
def test_every_address_check_refuses_a_disguised_literal(host: str) -> None:
    from drover.extensions.package import local
    from drover.http import Problem
    from drover.mcp.service import ConnectionBody
    from drover.mcp.service import _validate as mcp_validate
    from drover.models.connections import _address as model_address
    from drover.push.channel import address as push_address
    from drover.voice.providers import _address as speech_address
    from drover.voice.realtime import _realtime_address
    from drover.voice.service import _private

    url = f"https://{host}:8443/v1"
    for allow in (False, True):
        with pytest.raises(ValueError, match=r".*"):
            speech_address(url, allow_private=allow)
        with pytest.raises(ValueError, match=r".*"):
            _realtime_address(url, "voice", allow)
        with pytest.raises(ValueError, match=r".*"):
            transport._validate_base_url(url, allow)
    with pytest.raises(ValueError, match="Invalid address"):
        push_address(url)
    with pytest.raises(ValueError, match=r".*"):
        local(url)
    with pytest.raises(Problem):
        model_address(url)
    with pytest.raises(ValueError, match="http or https address"):
        mcp_validate(ConnectionBody(name="tools", url=url), DEFAULT)
    assert _private(url)


@pytest.mark.parametrize("value", _REFUSED_LITERALS)
def test_every_address_check_shares_the_refused_ranges(value: str) -> None:
    from drover.extensions.package import local
    from drover.push.channel import address as push_address
    from drover.voice.providers import _address as speech_address
    from drover.voice.realtime import _realtime_address
    from drover.voice.service import _private

    host = f"[{value}]" if ":" in value else value
    url = f"https://{host}:8443/v1"
    with pytest.raises(ValueError, match="private addresses"):
        speech_address(url)
    assert speech_address(url, allow_private=True)
    with pytest.raises(ValueError, match="not public"):
        _realtime_address(url, "voice")
    assert _realtime_address(url, "voice", True).startswith("wss://")
    with pytest.raises(ValueError, match="Invalid address"):
        push_address(url)
    assert local(url)
    assert _private(url)
    assert transport.private_literal(url)


def test_public_addresses_stay_usable_at_every_check() -> None:
    from drover.extensions.package import local
    from drover.mcp.service import ConnectionBody
    from drover.mcp.service import _validate as mcp_validate
    from drover.models.connections import _address as model_address
    from drover.push.channel import address as push_address
    from drover.voice.providers import _address as speech_address
    from drover.voice.realtime import _realtime_address
    from drover.voice.service import _private

    for url in ("https://api.example.com:8443/v1", "https://8.8.8.8:8443/v1"):
        assert speech_address(url) == url + "/"
        assert _realtime_address(url, "voice").startswith("wss://")
        assert str(push_address(url)) == url
        assert not local(url)
        assert not _private(url)
        assert model_address(url) == url
        assert mcp_validate(ConnectionBody(name="tools", url=url), DEFAULT)[1] == url
    assert not _private("https://[2606:4700:4700::1111]/v1")
    assert _private("https://speech.internal/v1") and _private("https://speech/v1")
    assert model_address("http://localhost:11434/v1") == "http://localhost:11434/v1"


def test_github_reaches_a_private_address_only_when_the_operator_named_another_host() -> None:
    from drover.git.github import GitHubHost, GitHubSettings

    assert GitHubHost(GitHubSettings())._allow_private is False
    own = GitHubSettings(
        web_address="https://github.internal.example/",
        api_address="https://github.internal.example/api/v3/",
    )
    assert GitHubHost(own)._allow_private is True
    with pytest.raises(ValueError, match="plain digits"):
        GitHubHost(GitHubSettings(api_address="https://\u2460\u2461\u2466.0.0.1/"))


async def test_github_refuses_its_own_name_when_it_resolves_to_a_private_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from drover.git.github import GitHubHost, GitHubSettings
    from drover.git.hosts import GitHostError

    async def poisoned(host: str, port: int, family: int) -> list[tuple[str, int, int]]:
        del host, family
        return [("127.0.0.1", port, socket.AF_INET)]

    monkeypatch.setattr(transport, "_resolve", poisoned)
    github = GitHubHost(GitHubSettings())

    with pytest.raises(GitHostError, match="could not be reached"):
        await github._request("GET", "https://api.github.com/user", token=None)
