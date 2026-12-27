"""Offline contract shared by repository hosts."""

import json
import secrets
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from forge_samples import install, merge_request, pull, signed, webhook

from drover.git.forge import Forge, mentioned
from drover.git.github_forge import GitHubForge
from drover.git.gitlab_forge import GitLabForge


def check_delivery(host: Forge, body: bytes, headers: dict[str, str], installation: str) -> None:
    event = host.verify(headers, body)
    assert (event.repository, event.installation) == ("52", installation)
    assert event.changes[0].kind == "open" and event.changes[0].card == 1
    assert host.verify(headers | {"x-github-delivery": "altered"}, body) == event
    for invalid in (body + b" ", body * 4000):
        with pytest.raises(ValueError):
            host.verify(headers, invalid)
    with pytest.raises(ValueError):
        host.verify({}, body)


async def check_pages(host: GitHubForge, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = AsyncMock(
        side_effect=[
            {"repositories": [{"full_name": "owner/sample", "id": 52}]},
            {"__array__": []},
            {"__array__": []},
            {"__array__": [pull()["pull_request"]] * 20},
            {"__array__": []},
            {"__array__": []},
            {"check_runs": []},
            {"__array__": []},
            {"check_runs": []},
        ]
    )
    monkeypatch.setattr(host, "_request", replies)
    monkeypatch.setattr(host, "_installation_credential", AsyncMock())
    await assert_page(host, "81")
    assert "page=2" in replies.await_args_list[3].args[1]


async def test_app_installation(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = secrets.token_hex()
    monkeypatch.setenv("DROVER__GIT__GITHUB__WEBHOOKSECRET", secret)
    host = GitHubForge()
    body = json.dumps(pull()).encode()
    check_delivery(host, body, signed(secret, body), "81")
    await check_pages(host, monkeypatch)
    assert mentioned("P-1", "P-2") is None and mentioned("XP-2") is None


async def assert_page(host: Forge, installation: str) -> None:
    page = await host.poll(installation, "owner/sample", "52", 2)
    assert page.cursor == 3 and len(page.changes) == 20
    assert all(c.kind == "open" and c.key == "31" and c.card == 1 for c in page.changes)


async def test_managed_installation(monkeypatch: pytest.MonkeyPatch) -> None:
    key = install(monkeypatch, uuid4())
    host = GitLabForge.configured()
    assert host and host.managed
    installation = str(host.managed.id)
    payload = merge_request()
    body = json.dumps(payload).encode()
    headers = webhook(key, body)
    check_delivery(host, body, headers, installation)
    for wrong in [
        webhook(key, body, 600),
        webhook(secrets.token_bytes(32), body),
        headers | {"webhook-id": str(uuid4())},
    ]:
        with pytest.raises(ValueError):
            host.verify(wrong, body)
    for change in [{"visibility_level": 0}, {"id": 53}, {"path_with_namespace": "owner/other"}]:
        invalid = json.dumps(payload | {"project": payload["project"] | change}).encode()
        with pytest.raises(ValueError):
            host.verify(webhook(key, invalid), invalid)
    item = payload["object_attributes"]
    sha = item["last_commit"]["id"]

    def signed_events(data: dict[str, object]) -> list[str]:
        raw = json.dumps(payload | data).encode()
        return [change.kind for change in host.verify(webhook(key, raw), raw).changes]

    pipeline = {"status": "failed", "sha": sha, "finished_at": item["updated_at"], "id": 44}
    assert signed_events({"object_kind": "pipeline", "object_attributes": pipeline}) == ["failed"]
    with pytest.raises(TypeError):
        signed_events(
            {"object_kind": "pipeline", "object_attributes": pipeline | {"finished_at": None}}
        )
    assert signed_events(
        {
            "object_kind": "push",
            "after": sha,
            "ref": "refs/heads/P-1",
            "commits": [{"id": sha, "message": "P-1", "timestamp": item["updated_at"]}],
        }
    ) == ["commit", "push"]
    assert signed_events(
        {
            "object_kind": "note",
            "merge_request": item,
            "object_attributes": {"created_at": item["updated_at"], "id": 32},
        }
    ) == ["review"]
    assert not signed_events({"object_attributes": item | {"state": "merged"}})
    assert signed_events(
        {"object_attributes": item | {"state": "merged", "merged_at": item["updated_at"]}}
    ) == ["merged"]
    row = item | {"sha": item["last_commit"]["id"]}
    replies = AsyncMock(
        side_effect=[
            {"id": 52, "visibility": "public", "path_with_namespace": "owner/sample"},
            [],
            [],
            [row] * 20,
            [],
        ]
    )
    monkeypatch.setattr(host, "_get", replies)
    await assert_page(host, installation)
    assert "page=2" in replies.await_args_list[3].args[0]
    with pytest.raises(ValueError):
        await host.resolve(str(uuid4()), "owner/sample")
    assert replies.await_count == 5
    note = json.dumps(payload | {"object_kind": "note"}).encode()
    assert not host.verify(webhook(key, note), note).changes
    replies.side_effect = [
        {"id": 52, "visibility": "public", "path_with_namespace": "owner/sample"},
        [row],
        [],
        [],
        [],
    ]
    latest = await host.poll(installation, "owner/sample", "52", 9)
    assert latest.changes[0].key == "31" and latest.cursor == 1
    monkeypatch.setenv("DROVER__GIT__GITLAB__SIGNINGTOKEN", "")
    assert GitLabForge.configured() is None
