"""Every Python git host through the one git host suite (git_host_suite.py), offline.

Ports GitHubConformanceTests.cs: the GitHub host is served hand-written answers in the shape of
GitHub's documented REST and device-flow responses (the .NET rig's ``Answer``), from a local https
server. No real GitHub produced them. The host's connector trusts the certificate made here, in
place of .NET's message handler; ``Unreachable`` is a closed port. A new host joins by adding a rig.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import ssl
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

pytest.register_assert_rewrite("git_host_suite")

from git_host_suite import (
    ACCOUNT_ID,
    ACCOUNT_LOGIN,
    CHECKS,
    DEVICE_CODE,
    ISSUED_TOKEN,
    PERSONAL_LOGIN,
    PERSONAL_TOKEN,
    REPOSITORY_NAMES,
    USER_CODE,
    USER_TOKEN,
    GitHostAnswer,
    GitHostRig,
    Rig,
    scenarios_for,
)

from drover.git import github
from drover.git.github import GitHubHost, GitHubSettings
from drover.git.hosts import GitHostError, GitHostFailure
from drover.providers.transport import ValidatedResolver

_CLIENT_ID = "Iv23-test-client"


@cache
def _app_key() -> str:
    """The app's key, made for this run (the .NET rig's RSA.Create(2048))."""
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


@cache
def _certificate() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """A certificate made here for the loopback address: the server's context, and a client's that
    trusts it and nothing else."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    with tempfile.TemporaryDirectory() as folder:
        chain = Path(folder) / "chain.pem"
        chain.write_bytes(
            pem
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        server.load_cert_chain(chain)
    client = ssl.create_default_context(cadata=pem.decode())
    return server, client


def _json(status: int, value: object) -> web.Response:
    return web.Response(status=status, text=json.dumps(value), content_type="application/json")


def _poll(answer: GitHostAnswer) -> dict[str, object]:
    match answer:
        case GitHostAnswer.WAITING:
            return {"error": "authorization_pending"}
        case GitHostAnswer.SLOW_DOWN:
            return {"error": "slow_down", "interval": 10}
        case GitHostAnswer.DENIED:
            return {"error": "access_denied"}
        case GitHostAnswer.EXPIRED:
            return {"error": "expired_token"}
        case _:
            return {"access_token": USER_TOKEN, "token_type": "bearer", "scope": ""}


def _answer(answer: GitHostAnswer, method: str, path: str) -> web.Response:
    """GitHubConformanceTests.Answer."""
    if answer is GitHostAnswer.UNAVAILABLE:
        return _json(503, {})
    if answer is GitHostAnswer.MALFORMED:
        return web.Response(status=200, text="<html>maintenance</html>", content_type="text/html")
    bad_credentials = {"message": "Bad credentials"}
    match method, path:
        case "POST", "/login/device/code":
            return _json(
                200,
                {
                    "device_code": DEVICE_CODE,
                    "user_code": USER_CODE,
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 899,
                    "interval": 5,
                },
            )
        case "POST", "/login/oauth/access_token":
            return _json(200, _poll(answer))
        case "GET", "/user/installations":
            return _json(
                200,
                {
                    "total_count": 1,
                    "installations": [
                        {
                            "id": int(ACCOUNT_ID),
                            "account": {"login": ACCOUNT_LOGIN, "type": "Organization"},
                        }
                    ],
                },
            )
        case "POST", _ if path == f"/app/installations/{ACCOUNT_ID}/access_tokens":
            if answer is GitHostAnswer.ACCOUNT_GONE:
                return _json(404, {"message": "Not Found"})
            expires = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
            return _json(
                201, {"token": ISSUED_TOKEN, "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ")}
            )
        case "GET", "/user":
            if answer is GitHostAnswer.TOKEN_REFUSED:
                return _json(401, bad_credentials)
            return _json(200, {"login": PERSONAL_LOGIN, "type": "User"})
        case "GET", "/user/orgs":
            if answer is GitHostAnswer.ORGANIZATIONS_HIDDEN:
                return _json(403, {"message": "Resource not accessible by personal access token"})
            return _json(200, [{"login": ACCOUNT_LOGIN, "type": "Organization"}])
        case "GET", "/user/repos":
            if answer is GitHostAnswer.TOKEN_REFUSED:
                return _json(401, bad_credentials)
            organization = {"login": ACCOUNT_LOGIN, "type": "Organization"}
            return _json(
                200,
                [
                    {"name": REPOSITORY_NAMES[0], "private": True, "owner": organization},
                    {"name": REPOSITORY_NAMES[1], "private": False, "owner": organization},
                    {
                        "name": "notes",
                        "private": True,
                        "owner": {"login": PERSONAL_LOGIN, "type": "User"},
                    },
                ],
            )
        case "GET", "/installation/repositories":
            return _json(
                200,
                {
                    "total_count": 2,
                    "repositories": [
                        {"name": REPOSITORY_NAMES[0], "private": True},
                        {"name": REPOSITORY_NAMES[1], "private": False},
                    ],
                },
            )
        case "DELETE", _:
            return web.Response(status=204)
        case _:
            return _json(404, {"message": "Not Found"})


type Override = Callable[[str, str], web.Response | None]


@asynccontextmanager
async def github_rig(
    answer: GitHostAnswer, override: Override | None = None
) -> AsyncIterator[GitHostRig]:
    """A host with the app set up, unless the answer says it is not, and the requests it sent.
    ``override`` answers a request in its own way where it returns a response."""
    server_context, client_context = _certificate()
    sent: list[str] = []

    async def serve(request: web.Request) -> web.StreamResponse:
        body = await request.text()
        headers = " ".join(f"{name}: {value}" for name, value in request.headers.items())
        sent.append(f"{request.method} {request.url} {headers} {body}")
        special = override(request.method, request.path) if override else None
        return special or _answer(answer, request.method, request.path)

    application = web.Application()
    application.router.add_route("*", "/{tail:.*}", serve)
    server = TestServer(application)
    await server.start_server(ssl=server_context)
    # Nothing listens on port 1 of the loopback address.
    port = 1 if answer is GitHostAnswer.UNREACHABLE else server.port
    root = f"https://127.0.0.1:{port}/"
    settings = GitHubSettings(
        client_id="" if answer is GitHostAnswer.NOT_SET_UP else _CLIENT_ID,
        private_key=_app_key(),
        app_slug="drover-test",
        web_address=root,
        api_address=root,
    )
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                github,
                "guarded_connector",
                lambda allow_private, **_: aiohttp.TCPConnector(
                    resolver=ValidatedResolver(allow_private), ssl=client_context
                ),
            )
            yield GitHostRig(GitHubHost(settings), lambda: list(sent))
    finally:
        await server.close()


ADAPTERS: dict[str, tuple[Rig, bool]] = {"github": (github_rig, GitHubHost.accepts_tokens)}
"""Each host's rig and its claim: whether it accepts personal access tokens."""


@pytest.mark.parametrize(
    ("adapter", "check"),
    [
        (adapter, check)
        for adapter, (_, accepts_tokens) in ADAPTERS.items()
        for check in scenarios_for(accepts_tokens)
    ],
)
async def test_passes_the_git_host_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter][0])


async def test_every_host_is_asked_exactly_the_scenarios_it_claims() -> None:
    """What a host claims decides what it is asked, and every scenario is asked of some claim."""
    for adapter, (rig, claimed) in ADAPTERS.items():
        async with rig(GitHostAnswer.READY) as under_test:
            assert under_test.host.accepts_tokens is claimed, adapter
    with_tokens, without_tokens = set(scenarios_for(True)), set(scenarios_for(False))
    assert with_tokens | without_tokens == set(CHECKS)
    assert without_tokens - with_tokens == {"a_host_that_does_not_accept_tokens_refuses_one"}
    assert all("token" in name for name in with_tokens - without_tokens)
    # GitHostConformance.cs has 24 cases for a host that accepts tokens (theories expanded).
    assert len(with_tokens) == 24
    assert len(without_tokens) == 17


# The GitHub host's own checks, at parity with GitHubHost.Failure and ListTokenAccounts.


async def test_a_host_that_asks_for_fewer_requests_is_unavailable_not_a_refusal() -> None:
    # GitHubHost.Failure: 429 is Unavailable, so a sign-in keeps polling and a check can be retried.
    def busy(_: str, __: str) -> web.Response:
        return _json(429, {"message": "API rate limit exceeded"})

    async with github_rig(GitHostAnswer.READY, busy) as rig:
        host = rig.host
        calls: list[Callable[[], Awaitable[object]]] = [
            lambda: host.poll_sign_in(DEVICE_CODE),
            lambda: host.issue_credential(ACCOUNT_ID, [], "read"),
            lambda: host.list_token_accounts(PERSONAL_TOKEN),
        ]
        for call in calls:
            with pytest.raises(GitHostError) as raised:
                await call()
            assert raised.value.failure is GitHostFailure.UNAVAILABLE
            assert raised.value.unavailable


async def test_an_unreadable_organization_list_is_malformed_and_not_taken_as_hidden() -> None:
    # ListTokenAccounts skips the organizations only when GitHub refuses to list them.
    def unreadable(method: str, path: str) -> web.Response | None:
        if (method, path) == ("GET", "/user/orgs"):
            return web.Response(status=200, text="<html>", content_type="text/html")
        return None

    async with github_rig(GitHostAnswer.READY, unreadable) as rig:
        with pytest.raises(GitHostError) as raised:
            await rig.host.list_token_accounts(PERSONAL_TOKEN)
        assert raised.value.failure is GitHostFailure.MALFORMED


async def test_an_owner_whose_name_a_helper_may_not_hold_is_left_out() -> None:
    # GitRules.IsLogin: a login starts with a letter or digit, as git_accounts' check requires.
    def odd_owner(method: str, path: str) -> web.Response | None:
        if (method, path) == ("GET", "/user/orgs"):
            return _json(200, [{"login": "-dash", "type": "Organization"}])
        return None

    async with github_rig(GitHostAnswer.READY, odd_owner) as rig:
        accounts = await rig.host.list_token_accounts(PERSONAL_TOKEN)
        assert [account.login for account in accounts] == ["alice-dev", "barn-works"]
