"""Exercise one-use delivery to an offline TLS peer, including hostile responses."""

import asyncio
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPSConnection
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from conformance_http import RecordedServer, load
from standin_tls import certificate

from drover.policy import DEFAULT, Policy
from drover.private_input import broker
from drover.private_input.scope import Scope, question


def _scope() -> Scope:
    prompt = question(
        {"reason": "Build", "fields": ["githubToken"], "repository": "sample/repository"}, DEFAULT
    )
    assert prompt
    return Scope(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "model", uuid4(), "approval", prompt
    )


async def test_single_delivery_filtered_over_tls(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    token = secrets.token_urlsafe(48)
    server_ssl, client_ssl = certificate(("localhost",))
    peer = RecordedServer(load("private-input", "runs", {"{echo}": token}), ssl=server_ssl)
    port = urlsplit(await peer.start()).port

    def loopback(host: str, timeout: float) -> HTTPSConnection:
        assert host == "api.github.com"
        return HTTPSConnection("localhost", port=port, context=client_ssl, timeout=timeout)

    monkeypatch.setattr(broker, "HTTPSConnection", loopback)
    store = broker.Broker(capacity=1)
    expiry = datetime.now(UTC) + timedelta(minutes=1)
    try:
        for expected in ("passed", "unavailable", "unavailable", "unavailable", "unavailable"):
            scope = _scope()
            assert store.put(scope, expiry, token)
            assert not store.put(_scope(), expiry, token)
            assert not store.put(scope, expiry, token)
            assert await store.use(replace(scope, thread=uuid4()), expiry) == "unavailable"
            results = await asyncio.gather(store.use(scope, expiry), store.use(scope, expiry))
            assert sorted(results) == sorted((expected, "unavailable"))
        assert len(peer.sent) == 5
        for request in peer.sent:
            assert (
                request.method == "GET" and request.path == "/repos/sample/repository/actions/runs"
            )
            assert request.query == "per_page=1" and not request.body
            assert request.headers["Authorization"] == "Bearer " + token
        assert token not in caplog.text
    finally:
        store.close()
        await peer.close()


async def test_expiry_and_authenticated_context(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, token = _scope(), secrets.token_urlsafe(32)
    store = broker.Broker()
    expiry = datetime.now(UTC) + timedelta(minutes=1)
    monkeypatch.setattr(
        broker, "HTTPSConnection", lambda *args, **kwargs: pytest.fail("No delivery allowed")
    )
    assert not store.put(scope, datetime.now(UTC), token)
    assert store.put(scope, expiry, token)
    old = store._entries[scope]
    assert token.encode() not in old.sealed and token not in repr(old)
    assert await store.use(scope, expiry + timedelta(seconds=1)) == "unavailable"
    assert not any(old.key) and not old.sealed
    assert store.put(scope, expiry, token)
    assert old.nonce != store._entries[scope].nonce
    store_deadline = store._entries[scope].deadline
    monkeypatch.setattr(broker, "monotonic", lambda: store_deadline)
    assert await store.use(scope, expiry) == "expired"
    assert not store._entries


def test_only_registered_fields_and_destinations() -> None:
    args = {"reason": "Build", "fields": ["githubToken"], "repository": "sample/repository"}
    assert question(args, Policy.load({"Drover__Policy__Rules__AllowWebTools": "false"})) is None
    for invalid in ("sample/..", "foo/bar?x=1", "a/b/c", "https://example.test", "a/b#", "a/%2f"):
        assert question(args | {"repository": invalid}, DEFAULT) is None
    for key in ("destination", "url", "userId", "answer", "operation", "githubToken"):
        assert question(args | {key: "unexpected"}, DEFAULT) is None
    for fields in ([], ["answer"], ["password"], ["githubToken", "githubToken"]):
        assert question(args | {"fields": fields}, DEFAULT) is None
