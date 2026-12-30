"""Offline contract shared by repository hosts."""

import json
import secrets
from unittest.mock import AsyncMock

import pytest
from forge_samples import pull, signed

from drover.git.forge import Forge, mentioned
from drover.git.github_forge import GitHubForge


def check_delivery(host: Forge, secret: str) -> None:
    body = json.dumps(pull()).encode()
    headers = signed(secret, body)
    event = host.verify(headers, body)
    assert (event.repository, event.installation) == ("52", "81")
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
    page = await host.poll("81", "owner/sample", "52", 2)
    assert page.cursor == 3 and len(page.changes) == 20
    assert "page=2" in replies.await_args_list[1].args[1]


async def test_app_installation(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = secrets.token_hex()
    monkeypatch.setenv("DROVER__GIT__GITHUB__WEBHOOKSECRET", secret)
    host = GitHubForge()
    check_delivery(host, secret)
    await check_pages(host, monkeypatch)
    assert mentioned("P-1", "P-2") is None and mentioned("XP-2") is None
