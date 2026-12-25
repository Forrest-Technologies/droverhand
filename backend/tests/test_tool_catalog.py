"""Ready tool servers: the shipped catalog, its reader, and a suggestion that contacts nothing."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from drover.mcp.tool_catalog import CatalogProblem, catalog, read_catalog, shipped
from drover.policy import DEFAULT, Policy


def test_shipped_catalog_has_ready_servers_including_unsigned() -> None:
    entries = shipped()
    assert len(entries) >= 4
    assert sum(1 for entry in entries if entry.auth == "none") >= 2
    assert {entry.id for entry in entries} >= {
        "learn-docs",
        "cloudflare-docs",
        "repository-docs",
        "library-docs",
    }
    for entry in entries:
        assert entry.url.startswith("https://")
        assert entry.purpose
        assert "?" not in entry.url


def test_reader_refuses_unknown_fields_duplicates_and_plain_http() -> None:
    good = json.loads(
        (Path(__file__).parents[1] / "drover" / "catalog" / "tool-servers.json").read_text()
    )
    read_catalog(good, source="drover", allow_private=False)
    broken = json.loads(json.dumps(good))
    broken["entries"][0]["extra"] = "no"
    with pytest.raises(CatalogProblem, match="does not know"):
        read_catalog(broken, source="drover", allow_private=False)
    twice = json.loads(json.dumps(good))
    twice["entries"].append(twice["entries"][0])
    with pytest.raises(CatalogProblem, match="used twice"):
        read_catalog(twice, source="drover", allow_private=False)
    http = json.loads(json.dumps(good))
    http["entries"][0]["url"] = "http://tools.example.test/mcp"
    with pytest.raises(CatalogProblem, match="https"):
        read_catalog(http, source="drover", allow_private=False)


def test_operator_private_address_follows_the_deployment_rule() -> None:
    payload = {
        "version": 1,
        "entries": [
            {
                "id": "local-docs",
                "name": "Local documentation",
                "purpose": "Read documentation on this network.",
                "publisher": "This server",
                "homepage": "https://docs.example.test",
                "url": "https://127.0.0.1/mcp",
                "transport": "streamable_http",
                "auth": "none",
                "credentialScope": "space",
                "knownTools": [],
            }
        ],
    }
    with pytest.raises(CatalogProblem):
        read_catalog(payload, source="operator", allow_private=False)
    found = read_catalog(payload, source="operator", allow_private=True)
    assert found[0].id == "local-docs"


def test_hosted_policy_still_loads_the_shipped_catalog() -> None:
    hosted = Policy.resolve("hosted", {}, protected_keys=True, terms="1")
    assert catalog(DEFAULT)
    assert not hosted.enabled("AllowToolConnections")
    assert uuid4()


async def test_suggest_connection_contacts_nothing_and_repeat_draws_no_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from typing import cast

    from drover.data import TenantWork
    from drover.mcp.suggest import suggest
    from drover.worker.ledger import Claim

    calls = {"n": 0}

    def boom(*_args: object, **_kwargs: object) -> None:
        calls["n"] += 1
        raise AssertionError("suggest_connection must not open a network connection")

    monkeypatch.setattr("httpx.AsyncClient.request", boom)
    monkeypatch.setattr("httpx.Client.request", boom)

    class Connection:
        def __init__(self) -> None:
            self.rows: list[dict[str, object]] = []

        async def fetch(self, *_args: object) -> list[dict[str, object]]:
            return self.rows

    class Work:
        def __init__(self) -> None:
            self.connection = Connection()

    fake = Work()
    work = cast(TenantWork, fake)
    claim = Claim(uuid4(), uuid4(), uuid4(), "worker", 1, uuid4(), uuid4(), uuid4())
    unknown = await suggest(work, DEFAULT, claim, {"entry_id": "missing"})
    assert unknown == {"error": "There is no such entry."}
    shown = await suggest(
        work, DEFAULT, claim, {"entry_id": "learn-docs", "reason": "Need the docs."}
    )
    assert shown["message"] == "A card was shown. The person decides."
    assert shown["entryId"] == "learn-docs"
    assert shown["repeat"] is False
    fake.connection.rows = [{"result": shown}]
    again = await suggest(work, DEFAULT, claim, {"entry_id": "learn-docs"})
    assert again["repeat"] is True
    assert "name" not in again
    hosted = Policy.resolve("hosted", {}, protected_keys=True, terms="1")
    refused = await suggest(work, hosted, claim, {"entry_id": "learn-docs"})
    assert refused == {"error": "This server does not allow adding tool servers."}
    assert calls["n"] == 0
