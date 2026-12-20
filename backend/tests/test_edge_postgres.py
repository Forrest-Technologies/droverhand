"""Limits at the HTTP edge count the real client, the paired connector or the signed-in person."""

import os
import secrets
from uuid import uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.connectors.auth import ConnectorAuthentication
from drover.connectors.contracts import PairConnectorRequest
from drover.connectors.service import Connectors
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.proxies import TrustedProxies
from drover.throttle import Limit, RateLimits
from drover.vault import Vault

PROXY = "172.30.80.250"


def _behind_proxy(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(PROXY, 4000))  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


async def test_sign_in_flood_behind_the_proxy_locks_out_only_its_own_address(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    victim = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Victim", secrets.token_urlsafe(24)
    )
    refresh = {"refreshToken": tickets.issue("refresh", victim)}
    attempt = {"email": "x@example.test", "password": "y"}
    attacker = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}
    person = {"X-Forwarded-For": "198.51.100.7", "X-Forwarded-Proto": "https"}

    app = create_app(app_pool, tickets, proxies=TrustedProxies([PROXY]))
    async with _behind_proxy(app) as client:
        for _ in range(10):
            spent = await client.post("/api/sign-in", json=attempt, headers=attacker)
            assert spent.status_code != 429
        refused = await client.post("/api/sign-in", json=attempt, headers=attacker)
        assert refused.status_code == 429 and not refused.content
        renewed = await client.post("/api/native/refresh", json=refresh, headers=person)
        assert renewed.status_code == 200
        assert renewed.headers["strict-transport-security"] == "max-age=15552000"
        # A client that names someone else's address in front of the proxy's hop gains nothing.
        forged = {"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}
        assert (await client.post("/api/sign-in", json=attempt, headers=forged)).status_code == 429

    # A proxy the operator did not name is one address, and its headers are not read.
    app = create_app(app_pool, tickets)
    async with _behind_proxy(app) as client:
        for _ in range(10):
            await client.post("/api/sign-in", json=attempt, headers=attacker)
        shared = await client.post("/api/native/refresh", json=refresh, headers=person)
        assert shared.status_code == 200
        assert "strict-transport-security" not in shared.headers


async def test_connector_output_is_limited_for_each_paired_connector(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    owner = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    service = Connectors(app_pool, DEFAULT)
    authentication = ConnectorAuthentication(app_pool, tickets)
    bearers = []
    for name in ("One", "Two"):
        pairing = await service.create_pairing(space, owner.user_id)
        paired = await service.pair(
            PairConnectorRequest(code=pairing.code, name=name, platform="macos", version="1")
        )
        token = authentication.issue(paired.identity)["accessToken"]
        bearers.append({"Authorization": f"Bearer {token}"})
    app = create_app(app_pool, tickets, limits=RateLimits(connector_output=Limit(3)))
    chunk = {"claimId": str(uuid4()), "stream": "stdout", "text": "x"}
    path = f"/api/connector/jobs/{uuid4()}/output"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        # A request that is not a connector's is refused before it is counted.
        for _ in range(5):
            assert (await client.post(path, json=chunk)).status_code == 401
        counted = [await client.post(path, json=chunk, headers=bearers[0]) for _ in range(3)]
        assert all(response.status_code not in {401, 429} for response in counted)
        refused = await client.post(path, json=chunk, headers=bearers[0])
        assert refused.status_code == 429 and not refused.content
        assert "retry-after" not in refused.headers
        # The limit is the connector's own: another one from the same address is not held back.
        other = await client.post(path, json=chunk, headers=bearers[1])
        assert other.status_code == counted[0].status_code
        # Only output is limited.
        claim = await client.post("/api/connector/jobs/claim", headers=bearers[0])
        assert claim.status_code != 429


async def test_push_test_limit_is_the_persons_own_and_answers_as_before(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    accounts = Accounts(app_pool)
    first = await accounts.create_first(f"{uuid4()}@example.test", "A", secrets.token_urlsafe(24))
    second = await accounts._create(
        f"{uuid4()}@example.test", "B", secrets.token_urlsafe(24), first=False, terms=None
    )
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    permits = DEFAULT.limit("MaxPushTestsPerMinute")
    body = {"endpoint": "https://notify.example.test/device"}

    def bearer(identity: object) -> dict[str, str]:
        return {"Authorization": "Bearer " + tickets.issue("access", identity)}  # type: ignore[arg-type]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        path = "/api/push/device/test"
        for _ in range(permits):
            assert (await client.post(path, json=body, headers=bearer(first))).status_code == 503
        refused = await client.post(path, json=body, headers=bearer(first))
        assert refused.status_code == 429 and not refused.content
        # Same address, another person: their allowance is untouched.
        assert (await client.post(path, json=body, headers=bearer(second))).status_code == 503
        # More tests than the sign-in allowance, from one address, leave sign-in open.
        for _ in range(12):
            await client.post(path, json=body, headers=bearer(first))
        attempt = await client.post(
            "/api/sign-in", json={"email": "x@example.test", "password": "y"}
        )
        assert attempt.status_code != 429


async def test_signed_in_attempts_are_counted_once_the_session_is_known(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """Changing a password and starting a native session need a session (AccountEndpoints.cs:30,
    NativeSessionEndpoints.cs:9) and the previous server limited them after authorization: a
    signed-in person's attempts are counted with the address's sign-ins, a stranger's are not."""
    tickets = Tickets([Fernet.generate_key()])
    password = secrets.token_urlsafe(24)
    email = f"{uuid4()}@example.test"
    person = await Accounts(app_pool).create_first(email, "P", password)
    bearer = {"Authorization": "Bearer " + tickets.issue("access", person)}
    wrong = {"currentPassword": secrets.token_urlsafe(24), "newPassword": secrets.token_urlsafe(24)}
    app = create_app(app_pool, tickets, limits=RateLimits(sign_in=Limit(3)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("198.51.100.18", 4000)),
        base_url="https://localhost",
    ) as client:
        path = "/api/account/password"
        for _ in range(6):
            assert (await client.post(path, json=wrong)).status_code == 401
            assert (await client.post("/api/native/session")).status_code == 401
            # A native credential does not start a native session, and is refused before counting.
            assert (await client.post("/api/native/session", headers=bearer)).status_code == 401
        counted = [await client.post(path, json=wrong, headers=bearer) for _ in range(3)]
        assert all(response.status_code == 400 for response in counted)
        refused = await client.post(path, json=wrong, headers=bearer)
        assert refused.status_code == 429 and not refused.content
        assert "retry-after" not in refused.headers
        # One allowance for the address: its sign-ins are refused too, and a stranger is still 401.
        attempt = {"email": "x@example.test", "password": "y"}
        assert (await client.post("/api/sign-in", json=attempt)).status_code == 429
        assert (await client.post(path, json=wrong)).status_code == 401
        # A body that is wrong is counted as well: the limit ran before the body was bound.
        assert (await client.post(path, content=b"{", headers=bearer)).status_code == 429

    app = create_app(app_pool, tickets, limits=RateLimits(sign_in=Limit(3)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        assert (await client.get("/api/antiforgery")).status_code == 204
        signed_in = await client.post(
            "/api/sign-in",
            json={"email": email, "password": password},
            headers={"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]},
        )
        assert signed_in.status_code == 200
        proof = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        started = [await client.post("/api/native/session", headers=proof) for _ in range(2)]
        assert all(response.status_code == 200 for response in started)
        refused = await client.post("/api/native/session", headers=proof)
        assert refused.status_code == 429 and not refused.content


async def test_native_refresh_uses_its_shared_allowance_without_spending_sign_in(
    app_pool: DatabasePool,
) -> None:
    app = create_app(app_pool, Tickets([Fernet.generate_key()]))
    body = {"refreshToken": "not-a-refresh-token"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("198.51.100.19", 4000)),
        base_url="https://localhost",
    ) as client:
        attempts = [await client.post("/api/native/refresh", json=body) for _ in range(120)]
        assert all(response.status_code == 401 for response in attempts)
        refused = await client.post("/api/native/refresh", json=body)
        assert refused.status_code == 429 and not refused.content
        sign_in = await client.post(
            "/api/sign-in", json={"email": "x@example.test", "password": "wrong"}
        )
        assert sign_in.status_code != 429


async def test_the_api_fallback_answers_a_signed_in_native_client(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """AntiforgeryFilter.cs:21-25 lets a request with a good bearer credential past without a
    token, on the fallback as on any operation, and the fallback answers an empty 404."""
    tickets = Tickets([Fernet.generate_key()])
    person = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "P", secrets.token_urlsafe(24)
    )
    bearer = {"Authorization": "Bearer " + tickets.issue("access", person)}
    app = create_app(app_pool, tickets)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        for method, path in (("POST", "/api/nope"), ("DELETE", "/api/session"), ("PUT", "/api")):
            response = await client.request(method, path, headers=bearer)
            assert response.status_code == 404 and not response.content
            assert "content-type" not in response.headers and "allow" not in response.headers
            refused = await client.request(method, path)
            assert refused.status_code == 400
            assert refused.json()["title"] == "The antiforgery token is missing or invalid."
