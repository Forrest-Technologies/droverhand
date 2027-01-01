"""Compare mapped method and path shapes. A match alone never proves behavior."""

import json
import re
import secrets
from pathlib import Path
from unittest.mock import create_autospec
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool
from drover.throttle import Limit, RateLimits
from drover.vault import Vault


def shape(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", "{}", path.rstrip("/"))


def test_registration_inventory() -> None:
    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(db, Tickets([Fernet.generate_key()]), vault=Vault([secrets.token_bytes(32)]))
    paths = app.openapi()["paths"]
    # Boundary strips trailing slashes before matching, so every API method must
    # have a directly reachable registration even if it also declares an alias.
    for path, operations in paths.items():
        if path.startswith("/api/") and path.endswith("/"):
            assert operations.keys() <= paths.get(path[:-1], {}).keys(), path
    implementation = {
        (method.upper(), shape(path))
        for path, item in paths.items()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete", "head", "options"}
    }
    reference = json.loads(
        (Path(__file__).parents[1] / "reference" / "contracts.json").read_bytes()
    )
    required = {
        (method, shape(row["path"])): row["name"]
        for row in reference
        for method in row["methods"] or []
    }
    missing = sorted(required.keys() - implementation)
    extra = sorted(
        implementation
        - required.keys()
        - {("GET", "/preview/file"), ("GET", "/health/live"), ("GET", "/health/ready")}
    )
    print(f"{len(required) - len(missing)}/{len(required)} server route shapes registered")
    for key in missing:
        print("Missing", *key, required[key] or "")
    assert not extra, extra
    assert not missing


def test_request_contracts() -> None:
    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(db, Tickets([Fernet.generate_key()]), vault=Vault([secrets.token_bytes(32)]))
    api = app.openapi()
    operations = {
        (m.upper(), shape(p)): op for p, verbs in api["paths"].items() for m, op in verbs.items()
    }
    source = Path(__file__).parents[1] / "reference"
    schemas = json.loads((source / "schemas.json").read_bytes())
    missing = []
    checked = 0
    queries = 0
    for route in json.loads((source / "contracts.json").read_bytes()):
        for method in route["methods"] or []:
            op = operations[method, shape(route["path"])]
            qs = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
            expected_qs = {p["name"] for p in route["parameters"]}
            queries += bool(expected_qs)
            assert qs == expected_qs, (method, route["path"], qs, expected_qs)
        if not route["request"]:
            continue
        expected = schemas[route["request"]]
        if not isinstance(expected, dict) or "properties" not in expected:
            continue
        for method in route["methods"]:
            operation = operations[method, shape(route["path"])]
            data = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
            )
            if "anyOf" in data:
                data = data["anyOf"][0]
            if "$ref" in data:
                data = api["components"]["schemas"][data["$ref"].split("/")[-1]]
            checked += 1
            # The reference exporter also marks nullable constructor parameters
            # required. ASP.NET accepts omissions unless explicitly configured.
            assert set(data.get("required", [])) <= set(expected.get("required", [])), route["path"]
            actual = set(data.get("properties", {}))
            required = set(expected["properties"])
            if actual != required:
                missing.append(
                    (route["path"], sorted(required - actual), sorted(actual - required))
                )
    assert (checked, queries) == (158, 45)
    for item in missing:
        print(item)
    assert not missing


_ANTIFORGERY = "The antiforgery token is missing or invalid."
# Operations the previous server mapped without RequireAuthorization: a stranger's bad body is the
# first thing wrong with the request.
_OPEN = {
    "CreateFirstAccount",
    "SignIn",
    "Register",
    "StartRegistration",
    "ResetPassword",
    "RequestPasswordReset",
    "RefreshNativeSession",
    "PairConnector",
    "RefreshConnector",
}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://localhost")


def _plain_app(db: DatabasePool) -> tuple[FastAPI, Tickets]:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(
        db,
        tickets,
        vault=Vault([secrets.token_bytes(32)]),
        limits=RateLimits(sign_in=Limit(100_000)),
    )
    return app, tickets


async def test_unmapped_requests_are_answered_as_the_previous_server_answered_them(
    app_pool: DatabasePool,
) -> None:
    """Program.cs:126 maps a fallback under /api, behind the antiforgery filter, for every method;
    NativeClientFiles.cs:46 maps one for every other address. Neither matches a file name."""
    app, _ = _plain_app(app_pool)

    def bare(response: httpx.Response, status: int = 404) -> None:
        assert response.status_code == status, (response.request.method, response.request.url)
        assert not response.content
        assert "content-type" not in response.headers
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["strict-transport-security"] == "max-age=15552000"

    def refused(response: httpx.Response) -> None:
        assert response.status_code == 400, (response.request.method, response.request.url)
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["title"] == _ANTIFORGERY
        assert "allow" not in response.headers

    async with _client(app) as client:
        # An address nothing is mapped at, and a method a mapped address does not take.
        for path in ("/api/nope", "/api", "/api/session/x", "/api/setup/x/y", "/api/sign-in"):
            for method in ("GET", "HEAD", "OPTIONS"):
                response = await client.request(method, path)
                bare(response)
                assert response.headers["cache-control"] == "no-store"
                assert "allow" not in response.headers
        for path in ("/api/nope", "/api/session", "/api/antiforgery", "/api/spaces"):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                refused(await client.request(method, path))
        # With the token the fallback answers.
        assert (await client.get("/api/antiforgery")).status_code == 204
        proof = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        for path in ("/api/nope", "/api/session", "/api/antiforgery"):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                response = await client.request(method, path, headers=proof)
                bare(response)
                assert "allow" not in response.headers
        client.cookies.clear()
        # A bearer credential that is not good does not stand in for the token.
        refused(await client.post("/api/nope", headers={"Authorization": "Bearer nope"}))
        # Outside /api there is no filter. The client's page is not this server's to send.
        for path in ("/nope", "/health/live/x", "/health/live", "/spaces/1"):
            for method in ("GET", "POST", "DELETE", "HEAD", "OPTIONS"):
                if (method, path) == ("GET", "/health/live"):
                    continue
                response = await client.request(method, path)
                bare(response)
                assert "allow" not in response.headers
                expected = None if path.startswith("/health") else "no-cache, no-store"
                assert response.headers.get("cache-control") == expected
        # A file name is not the fallback's: nothing is mapped, so nothing filters it.
        for method in ("GET", "POST", "DELETE"):
            bare(await client.request(method, "/api/nope.js"))
            bare(await client.request(method, "/nope.js"))
        # A path value of the wrong kind matched nothing: every such value was constrained.
        space = uuid4()
        bare(await client.get(f"/api/spaces/{space}/tool-connections/nope/tools"))
        bare(await client.get(f"/api/spaces/nope/bots/{uuid4()}"))
        refused(await client.put(f"/api/spaces/{space}/tool-connections/nope", json={}))
        # A mapped address that looks like a file name has no fallback to take another method.
        response = await client.request("DELETE", "/api/calls/a.b")
        bare(response, 405)
        assert response.headers["allow"] == "POST"


async def test_a_stranger_is_refused_before_the_body_is_judged(app_pool: DatabasePool) -> None:
    """UseAuthorization (Program.cs:109) runs before a body is bound, so a request with no
    credential is answered 401 whatever it carries. Only an open operation gets to the body."""
    app, _ = _plain_app(app_pool)
    reference = json.loads(
        (Path(__file__).parents[1] / "reference" / "contracts.json").read_bytes()
    )
    names = {
        (method, shape(row["path"])): row["name"]
        for row in reference
        for method in row["methods"] or []
    }
    wrong = []
    checked = 0
    async with _client(app) as client:
        for path, item in sorted(app.openapi()["paths"].items()):
            for method, operation in sorted(item.items()):
                if "requestBody" not in operation:
                    continue
                name = names[method.upper(), shape(path)]
                expected = 400 if name in _OPEN else 401
                url = re.sub(
                    r"\{[^}]+\}",
                    lambda _: str(uuid4()),
                    path.replace("{number}", "1"),
                )
                for body in (b"{", b"[1]"):
                    response = await client.request(
                        method.upper(),
                        url,
                        content=body,
                        headers={"content-type": "application/json"},
                    )
                    checked += 1
                    if response.status_code != expected:
                        wrong.append((name, method.upper(), path, body, response.status_code))
    assert checked == 328
    assert not wrong, wrong


async def test_a_stranger_spends_none_of_the_sign_in_allowance_on_signed_in_operations(
    app_pool: DatabasePool,
) -> None:
    """AccountEndpoints.cs:30-32 and NativeSessionEndpoints.cs:9-11 require authorization, and
    UseRateLimiter (Program.cs:111) runs after it: a refused stranger is never counted."""
    app = create_app(
        app_pool, Tickets([Fernet.generate_key()]), limits=RateLimits(sign_in=Limit(3))
    )
    change = {"currentPassword": "a" * 12, "newPassword": "b" * 12}
    async with _client(app) as client:
        for _ in range(8):
            assert (await client.post("/api/account/password", json=change)).status_code == 401
            assert (await client.post("/api/native/session")).status_code == 401
        # The address still has all of its allowance for an attempt that is counted.
        for _ in range(3):
            assert (await client.post("/api/sign-in", content=b"{")).status_code == 400
        refused = await client.post("/api/sign-in", content=b"{")
        assert refused.status_code == 429 and not refused.content
        assert (await client.post("/api/account/password", json=change)).status_code == 401
