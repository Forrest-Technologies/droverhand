"""Git credentials for one sandbox command.

The helper is shell text git runs, so these tests ask a real git for credentials through it
rather than reading the text.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Sequence
from typing import Literal
from uuid import uuid4

import pytest

from drover.git.command import (
    REUSE_MARGIN_SECONDS,
    GitCommandCredential,
    GitCommands,
    GitCredential,
    GrantedAccount,
    build_environment,
    scrub,
)
from drover.git.github import GitHubHost, GitHubSettings
from drover.git.hosts import GitHostError

_ACME = GitCredential("x-access-token", "token-for-acme", 0)
_BETA = GitCredential("x-access-token", "token-for-beta", 0)
_OWN = "personal-" + "value-of-a-person"
_FIRST, _INSTALLED = "issued-1-secret", "installation-secret"


def _build() -> dict[str, str]:
    return build_environment(
        [
            GitCommandCredential("github.com", "acme", _ACME),
            GitCommandCredential("github.com", "beta", _BETA),
        ]
    )


async def _fill(url: str) -> str:
    git = shutil.which("git")
    assert git is not None, "these tests need the host's git"
    # No global or system configuration, so only the environment under test decides.
    environment = {
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        **_build(),
    }
    process = await asyncio.create_subprocess_exec(
        git,
        "credential",
        "fill",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )
    output, _ = await asyncio.wait_for(process.communicate(f"url={url}\n\n".encode()), 30)
    return output.decode()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/acme/website.git", "token-for-acme"),
        ("https://github.com/ACME/website", "token-for-acme"),
        ("https://github.com/beta/api.git", "token-for-beta"),
    ],
)
async def test_git_is_given_the_credential_of_the_repositorys_owner(
    url: str, expected: str
) -> None:
    answer = await _fill(url)

    assert "username=x-access-token" in answer
    assert f"password={expected}" in answer


@pytest.mark.parametrize(
    "url",
    ["https://github.com/someone-else/website.git", "https://gitlab.example/acme/website.git"],
)
async def test_git_is_given_nothing_for_another_owner_or_host(url: str) -> None:
    assert "token-for-" not in await _fill(url)


def test_no_credential_gives_an_empty_environment() -> None:
    assert build_environment([]) == {}


def test_tokens_are_read_from_variables_and_never_written_into_the_helper() -> None:
    environment = _build()

    assert not [
        key
        for key, value in environment.items()
        if key.startswith("GIT_CONFIG_") and "token-for-" in value
    ]
    assert environment["GIT_TERMINAL_PROMPT"] == "0"
    assert environment["DROVER_GIT_TOKEN_1"] == _ACME.password
    assert environment["DROVER_GIT_TOKEN_2"] == _BETA.password


@pytest.mark.parametrize(
    ("host", "owner"),
    [
        ("github.com", "acme; rm -rf /"),
        ("github.com", "$(id)"),
        ("evil.com/x) echo", "acme"),
        ("github.com", "acme\n"),
    ],
)
def test_a_name_a_shell_would_read_is_refused(host: str, owner: str) -> None:
    with pytest.raises(ValueError, match="credential helper") as refused:
        build_environment([GitCommandCredential(host, owner, _ACME)])

    assert _ACME.password not in str(refused.value)


def test_a_credential_does_not_show_its_token_when_printed() -> None:
    assert "token-for-acme" not in repr(GitCommandCredential("github.com", "acme", _ACME))
    assert "token-for-acme" not in repr(
        GrantedAccount(uuid4(), "github", "1", "acme", "read", (), True, "token-for-acme")
    )


def test_scrub_replaces_each_secret_the_longest_first() -> None:
    assert scrub(
        b"a token-for-acme-long b token-for-acme c", ["token-for-acme", "token-for-acme-long"]
    ) == (b"a [redacted] b [redacted] c")
    assert scrub(b"nothing here", ["token-for-acme"]) == b"nothing here"
    assert scrub(b"kept", []) == b"kept"
    assert scrub(b"kept", [""]) == b"kept"


def test_scrub_drops_the_start_of_a_secret_that_a_limit_cut() -> None:
    assert scrub(b"password=token-for-a", ["token-for-acme"], cut=True) == b"password="
    assert scrub(b"password=token-for-a", ["token-for-acme"]) == b"password=token-for-a"
    assert scrub(b"ends in t", ["token-for-acme"], cut=True) == b"ends in "
    assert scrub(b"ends in x", ["token-for-acme"], cut=True) == b"ends in x"


class _Host:
    kind = "github"
    git_host = "github.com"
    setup_problem: str | None = None

    def __init__(self) -> None:
        self.asked: list[tuple[str, tuple[str, ...], str]] = []
        self.lifetime = 3600.0
        self.failure: GitHostError | None = None
        self.now = 1000.0

    async def issue_credential(
        self, account_id: str, repositories: Sequence[str], access: Literal["read", "write"]
    ) -> GitCredential:
        self.asked.append((account_id, tuple(repositories), access))
        if self.failure is not None:
            raise self.failure
        return GitCredential(
            "x-access-token", f"issued-{len(self.asked)}-secret", self.now + self.lifetime
        )


def _app(login: str = "acme", **changes: object) -> GrantedAccount:
    values: dict[str, object] = {
        "id": uuid4(),
        "host": "github",
        "external_id": "42",
        "login": login,
        "access": "write",
        "repositories": ("website",),
        "uses_token": False,
        "token": None,
    }
    values.update(changes)
    return GrantedAccount(**values)  # type: ignore[arg-type]


async def test_a_burst_of_commands_asks_the_host_once_and_a_late_one_asks_again() -> None:
    host = _Host()
    commands = GitCommands([host], clock=lambda: host.now)
    space, bot, account = uuid4(), uuid4(), _app()

    first = await commands.for_command(space, bot, [account])
    second = await commands.for_command(space, bot, [account])

    assert host.asked == [("42", ("website",), "write")]
    assert first.secrets == second.secrets == ("issued-1-secret",)
    assert first.environment["DROVER_GIT_TOKEN_1"] == _FIRST

    host.now += host.lifetime - REUSE_MARGIN_SECONDS + 1
    third = await commands.for_command(space, bot, [account])

    assert third.secrets == ("issued-2-secret",)
    assert commands.delivered(space, bot) == ("issued-1-secret", "issued-2-secret")


async def test_changed_access_and_another_bot_get_their_own_credential() -> None:
    host = _Host()
    commands = GitCommands([host], clock=lambda: host.now)
    space, bot, account = uuid4(), uuid4(), _app()

    await commands.for_command(space, bot, [account])
    await commands.for_command(space, bot, [_app(id=account.id, access="read")])
    await commands.for_command(space, bot, [_app(id=account.id, repositories=())])
    await commands.for_command(space, uuid4(), [account])

    assert host.asked == [
        ("42", ("website",), "write"),
        ("42", ("website",), "read"),
        ("42", (), "write"),
        ("42", ("website",), "write"),
    ]


async def test_an_account_its_host_cannot_serve_is_left_out_and_the_rest_is_given(
    caplog: pytest.LogCaptureFixture,
) -> None:
    host = _Host()
    host.failure = GitHostError("GitHub refused that request.")
    commands = GitCommands([host], clock=lambda: host.now)
    space, bot = uuid4(), uuid4()
    token = _app("beta", uses_token=True, token=_OWN)

    with caplog.at_level(logging.WARNING):
        access = await commands.for_command(
            space,
            bot,
            [_app(), token, _app("gamma", host="another"), _app("delta", uses_token=True)],
        )

    assert access.secrets == (_OWN,)
    assert access.environment["DROVER_GIT_USER_1"] == "beta"
    assert access.environment["DROVER_GIT_TOKEN_1"] == _OWN
    assert "DROVER_GIT_TOKEN_2" not in access.environment
    assert _OWN not in caplog.text
    assert "No github credential" in caplog.text


async def test_a_host_with_no_app_is_not_asked() -> None:
    host = _Host()
    host.setup_problem = "This server has no GitHub app yet."
    commands = GitCommands([host])

    access = await commands.for_command(uuid4(), uuid4(), [_app()])

    assert access.environment == {}
    assert host.asked == []


async def test_no_access_gives_nothing_and_asks_nobody() -> None:
    commands = GitCommands([])

    assert (await commands.for_command(uuid4(), uuid4(), [])).environment == {}


def _github(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, object]
) -> tuple[GitHubHost, list[object]]:
    host = GitHubHost(GitHubSettings(client_id="client", private_key="key", app_slug="drover"))
    sent: list[object] = []

    async def request(method: str, address: str, **named: object) -> dict[str, object]:
        sent.append((method, address, named.get("token"), named.get("payload")))
        return answer

    monkeypatch.setattr(host, "_request", request)
    monkeypatch.setattr(host, "_app_jwt", lambda: "app-proof")
    return host, sent


async def test_github_issues_a_credential_no_wider_than_the_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, sent = _github(
        monkeypatch, {"token": "installation-secret", "expires_at": "2030-01-02T03:04:05Z"}
    )

    written = await host.issue_credential("42", ["website", "api"], "write")
    read = await host.issue_credential("42", [], "read")

    assert written.username == read.username == "x-access-token"
    assert written.password == _INSTALLED
    assert written.expires_at == 1893553445.0
    assert sent == [
        (
            "POST",
            "https://api.github.com/app/installations/42/access_tokens",
            "app-proof",
            {
                "permissions": {"contents": "write", "pull_requests": "write", "metadata": "read"},
                "repositories": ["website", "api"],
            },
        ),
        (
            "POST",
            "https://api.github.com/app/installations/42/access_tokens",
            "app-proof",
            {"permissions": {"contents": "read", "metadata": "read"}},
        ),
    ]


@pytest.mark.parametrize("account", ["token:acme", "4/2", "", "٤٢"])
async def test_github_refuses_an_account_that_is_not_an_installation(
    monkeypatch: pytest.MonkeyPatch, account: str
) -> None:
    host, sent = _github(
        monkeypatch, {"token": "installation-secret", "expires_at": "2030-01-02T03:04:05Z"}
    )

    with pytest.raises(GitHostError, match="not one this server connected"):
        await host.issue_credential(account, [], "read")
    assert sent == []


@pytest.mark.parametrize(
    "answer",
    [
        {"token": "installation-secret"},
        {"expires_at": "2030-01-02T03:04:05Z"},
        {"token": "installation-secret", "expires_at": "soon"},
    ],
)
async def test_github_answer_without_a_token_or_an_end_is_refused_without_the_token(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, object]
) -> None:
    host, _ = _github(monkeypatch, answer)

    with pytest.raises(GitHostError) as refused:
        await host.issue_credential("42", [], "read")
    assert "installation-secret" not in str(refused.value)
