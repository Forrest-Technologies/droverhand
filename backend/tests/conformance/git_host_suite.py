"""What every git host must do, ported from
tests/Drover.Adapters.Conformance/Git/GitHostConformance.cs.

The suite holds the promises git access rests on: a sign-in ends in the accounts the person may
connect, with names a credential helper may hold; credentials are short-lived and narrowed as
asked; no failure message or description repeats a code or a token. An adapter joins by giving a
rig for each answer (test_git_host_conformance.py).

Differences from the .NET protocol, so a reader can map one to the other:

- ``ListRepositories(account)`` is ``list_repositories(account, None)`` and
  ``ListTokenRepositories(token, owner)`` is ``list_repositories("token:" + owner, token)``: the
  Python host reads the token account's id, which is ``GitRules.TokenAccountId(owner)``.
- ``IssueCredential(new GitCredentialRequest(account, repositories, access))`` is
  ``issue_credential(account, repositories, access)``; ``ExpiresAt`` is ``expires_at`` in seconds
  since the epoch.
- ``JsonSerializer.Serialize(x)`` and ``x.ToString()`` are ``json.dumps`` of the dataclass and
  ``repr(x)``; a failure's ``Message`` is ``str(error)``.
- A cancellation token is asyncio cancellation of the task that calls.

Claims: the one optional feature is ``accepts_tokens``. Where .NET returns early from a token
scenario for a host that does not claim it, this suite lists that scenario only for a host that
claims it, and lists ``a_host_that_does_not_accept_tokens_refuses_one`` (the .NET early branch of
``A_token_lists_its_owner_first...``) only for one that does not; ``scenarios_for`` says which.
"""

from __future__ import annotations

import dataclasses
import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Literal, Protocol

import pytest

from drover.git.command import GitCredential
from drover.git.hosts import (
    GitHostError,
    GitHostFailure,
    HostAccount,
    Repository,
    SignInPoll,
    SignInStep,
)

# region Scenario values (GitHostConformance's constants)

DEVICE_CODE = "device-code-7f3a"
"""The code the host gives the server to poll with. It must never reach a person or a message."""

USER_CODE = "WDJB-MJHT"
"""The code the person types at the host."""

USER_TOKEN = "user-token-55c1"  # noqa: S105 - a scenario value the host answers with, not a secret
"""The person's own token at the host, once they approve. It must never be kept or shown."""

PERSONAL_TOKEN = "personal-token-3d8c"  # noqa: S105 - a scenario value, not a secret
"""A personal access token the person pastes. Never kept by the adapter, shown, or in a message."""

PERSONAL_LOGIN = "Alice-Dev"
"""The person's own login, as the token's owner, in the case the host writes it."""

ISSUED_TOKEN = "issued-token-9b2e"  # noqa: S105 - a scenario value, not a secret
"""A credential the host issues."""

ACCOUNT_ID = "4242"
"""The account the person may connect."""

ACCOUNT_LOGIN = "Barn-Works"
"""Its name at the host, in the case the host writes it."""

REPOSITORY_NAMES = ("Website", "api")
"""The account's repositories, in the case the host writes them, out of order."""

# endregion

# region GitRules (src/Drover.Domain/Git/GitRules.cs)

_LOGIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38})$")
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_KIND = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
TOKEN_ACCOUNT_PREFIX = "token:"  # noqa: S105 - an id prefix, not a secret


def is_login(login: str) -> bool:
    return _LOGIN.fullmatch(login) is not None


def is_host(host: str) -> bool:
    return _HOST.fullmatch(host) is not None


def token_account_id(login: str) -> str:
    return f"{TOKEN_ACCOUNT_PREFIX}{login}"


# endregion


class GitHostAnswer(StrEnum):
    """How the git host answers in a scenario. The adapter's rig turns each into its host's real
    answer."""

    READY = "ready"
    """Everything works: sign-in is approved, the account has repositories, credentials issued."""
    WAITING = "waiting"
    """The person has not approved the sign-in yet."""
    SLOW_DOWN = "slow_down"
    """The host asks to be polled less often."""
    DENIED = "denied"
    """The person declined the sign-in."""
    EXPIRED = "expired"
    """The sign-in code ran out."""
    ACCOUNT_GONE = "account_gone"
    """The server's access to the account was removed at the host."""
    UNAVAILABLE = "unavailable"
    """The host is down."""
    UNREACHABLE = "unreachable"
    MALFORMED = "malformed"
    """The answer is not the host's JSON."""
    NOT_SET_UP = "not_set_up"
    """The operator has not set the host up."""
    TOKEN_REFUSED = "token_refused"  # noqa: S105 - a scenario name, not a secret
    """The host does not accept the personal access token."""
    ORGANIZATIONS_HIDDEN = "organizations_hidden"
    """The token may not list the person's organizations, as a token limited to chosen
    repositories may not."""


class GitHostUnderTest(Protocol):
    """IGitHost as the Python hosts have it (drover.git.hosts.GitHost plus issue_credential)."""

    @property
    def kind(self) -> str: ...
    @property
    def display_name(self) -> str: ...
    @property
    def git_host(self) -> str: ...
    @property
    def setup_problem(self) -> str | None: ...
    @property
    def accepts_tokens(self) -> bool: ...

    async def begin_sign_in(self) -> SignInStep: ...

    async def poll_sign_in(self, device_code: str) -> SignInPoll: ...

    async def list_token_accounts(self, token: str) -> tuple[HostAccount, ...]: ...

    async def list_repositories(
        self, account_id: str, token: str | None
    ) -> tuple[Repository, ...]: ...

    async def issue_credential(
        self, account_id: str, repositories: Sequence[str], access: Literal["read", "write"]
    ) -> GitCredential: ...


@dataclass(frozen=True, slots=True)
class GitHostRig:
    """A git host adapter aimed at a host that answers as asked. ``sent`` is the text of every
    request it sent, headers included, so the suite can see what left."""

    host: GitHostUnderTest
    sent: Callable[[], list[str]]


type Rig = Callable[[GitHostAnswer], AbstractAsyncContextManager[GitHostRig]]


async def _raises(call: Awaitable[object]) -> GitHostError:
    with pytest.raises(GitHostError) as raised:
        await call
    return raised.value


def _json(value: object) -> str:
    if isinstance(value, tuple):
        return json.dumps([dataclasses.asdict(item) for item in value], default=str)
    return json.dumps(dataclasses.asdict(value), default=str)  # type: ignore[call-overload]


# region Description


async def the_host_has_a_kind_a_name_and_a_git_host(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        host = under_test.host
        assert _KIND.fullmatch(host.kind), host.kind
        assert host.display_name.strip()
        assert is_host(host.git_host), host.git_host
        assert host.setup_problem is None


async def a_host_that_is_not_set_up_says_what_is_missing_and_refuses_to_start(rig: Rig) -> None:
    async with rig(GitHostAnswer.NOT_SET_UP) as under_test:
        host = under_test.host
        assert host.setup_problem and host.setup_problem.strip()
        thrown = await _raises(host.begin_sign_in())
        assert thrown.failure is GitHostFailure.NOT_SET_UP


# endregion

# region Sign-in


async def a_sign_in_starts_with_an_https_address_and_a_code_for_the_person(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        step = await under_test.host.begin_sign_in()

        assert step.verification_address.startswith("https://")
        assert step.user_code == USER_CODE
        assert step.device_code == DEVICE_CODE
        assert step.interval > timedelta(0)
        assert timedelta(0) < step.lifetime <= timedelta(minutes=15)


def _not_approved(answer: GitHostAnswer, state: str) -> Callable[[Rig], Awaitable[None]]:
    async def a_sign_in_that_is_not_approved_lists_no_accounts(rig: Rig) -> None:
        async with rig(answer) as under_test:
            poll = await under_test.host.poll_sign_in(DEVICE_CODE)

            assert poll.state == state
            assert poll.accounts == ()

    return a_sign_in_that_is_not_approved_lists_no_accounts


async def an_approved_sign_in_lists_the_accounts_with_names_a_helper_may_hold(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        poll = await under_test.host.poll_sign_in(DEVICE_CODE)

        assert poll.state == "done"
        (account,) = poll.accounts
        assert account.id == ACCOUNT_ID
        assert account.login == ACCOUNT_LOGIN.lower()
        assert is_login(account.login)


async def the_persons_own_token_is_not_part_of_what_a_sign_in_returns(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        poll = await under_test.host.poll_sign_in(DEVICE_CODE)

        assert USER_TOKEN not in _json(poll)
        assert USER_TOKEN not in repr(poll)


# endregion

# region Repositories And Credentials


async def repositories_are_listed_by_lowercase_name_in_order(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        repositories = await under_test.host.list_repositories(ACCOUNT_ID, None)

        assert [repository.name for repository in repositories] == ["api", "website"]


def _credential(access: Literal["read", "write"]) -> Callable[[Rig], Awaitable[None]]:
    async def a_credential_is_issued_for_the_repositories_asked_and_expires_on_its_own(
        rig: Rig,
    ) -> None:
        async with rig(GitHostAnswer.READY) as under_test:
            credential = await under_test.host.issue_credential(ACCOUNT_ID, ["website"], access)

            assert credential.password == ISSUED_TOKEN
            assert credential.username.strip()
            assert credential.expires_at < time.time() + timedelta(days=1).total_seconds()
            assert ISSUED_TOKEN not in repr(credential)
            assert any("website" in request for request in under_test.sent()), (
                "the credential is narrowed to the repository asked"
            )

    return a_credential_is_issued_for_the_repositories_asked_and_expires_on_its_own


# endregion

# region Personal Access Tokens


async def a_token_lists_its_owner_first_then_every_account_it_reaches_with_names_a_helper_may_hold(
    rig: Rig,
) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        accounts = await under_test.host.list_token_accounts(PERSONAL_TOKEN)

        assert [account.login for account in accounts] == [
            PERSONAL_LOGIN.lower(),
            ACCOUNT_LOGIN.lower(),
        ]
        assert all(
            is_login(account.login) and account.id == token_account_id(account.login)
            for account in accounts
        )
        assert [account.kind for account in accounts] == ["user", "organization"]
        assert PERSONAL_TOKEN not in _json(accounts)


async def a_host_that_does_not_accept_tokens_refuses_one(rig: Rig) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        thrown = await _raises(under_test.host.list_token_accounts(PERSONAL_TOKEN))
        assert thrown.failure is GitHostFailure.NOT_SET_UP


async def a_host_whose_app_is_not_set_up_still_checks_a_token(rig: Rig) -> None:
    async with rig(GitHostAnswer.NOT_SET_UP) as under_test:
        host = under_test.host
        assert host.setup_problem and host.setup_problem.strip()
        assert await host.list_token_accounts(PERSONAL_TOKEN), (
            "a token needs nothing the operator sets up"
        )


async def a_token_lists_the_repositories_of_one_owner_by_lowercase_name_in_order(
    rig: Rig,
) -> None:
    async with rig(GitHostAnswer.READY) as under_test:
        repositories = await under_test.host.list_repositories(
            token_account_id(ACCOUNT_LOGIN.lower()), PERSONAL_TOKEN
        )

        assert [repository.name for repository in repositories] == ["api", "website"]
        (website,) = [repository for repository in repositories if repository.name == "website"]
        assert website.private


async def a_token_that_may_not_list_organizations_still_finds_the_owners_of_its_repositories(
    rig: Rig,
) -> None:
    async with rig(GitHostAnswer.ORGANIZATIONS_HIDDEN) as under_test:
        accounts = await under_test.host.list_token_accounts(PERSONAL_TOKEN)

        assert [account.login for account in accounts] == [
            PERSONAL_LOGIN.lower(),
            ACCOUNT_LOGIN.lower(),
        ]


def _token_failure(
    answer: GitHostAnswer, failure: GitHostFailure
) -> Callable[[Rig], Awaitable[None]]:
    async def a_token_failure_is_a_git_host_exception_that_repeats_no_token(rig: Rig) -> None:
        async with rig(answer) as under_test:
            host = under_test.host
            calls: list[Callable[[], Awaitable[object]]] = [
                lambda: host.list_token_accounts(PERSONAL_TOKEN),
                lambda: host.list_repositories(
                    token_account_id(ACCOUNT_LOGIN.lower()), PERSONAL_TOKEN
                ),
            ]
            for call in calls:
                thrown = await _raises(call())
                assert thrown.failure is failure, (thrown.failure, str(thrown))
                assert PERSONAL_TOKEN not in str(thrown)

    return a_token_failure_is_a_git_host_exception_that_repeats_no_token


# endregion

# region Failures


def _failure(answer: GitHostAnswer, failure: GitHostFailure) -> Callable[[Rig], Awaitable[None]]:
    async def a_failure_is_a_git_host_exception_that_repeats_no_code_or_token(rig: Rig) -> None:
        async with rig(answer) as under_test:
            host = under_test.host
            calls: list[Callable[[], Awaitable[object]]] = [
                lambda: host.issue_credential(ACCOUNT_ID, [], "read")
            ]
            if answer is not GitHostAnswer.ACCOUNT_GONE:
                calls.append(lambda: host.poll_sign_in(DEVICE_CODE))
            for call in calls:
                thrown = await _raises(call())
                assert thrown.failure is failure, (thrown.failure, str(thrown))
                message = str(thrown)
                assert DEVICE_CODE not in message
                assert USER_TOKEN not in message
                assert ISSUED_TOKEN not in message

    return a_failure_is_a_git_host_exception_that_repeats_no_code_or_token


# endregion

type Check = Callable[[Rig], Awaitable[None]]

ALWAYS: dict[str, Check] = {
    "the_host_has_a_kind_a_name_and_a_git_host": the_host_has_a_kind_a_name_and_a_git_host,
    "a_host_that_is_not_set_up_says_what_is_missing_and_refuses_to_start": (
        a_host_that_is_not_set_up_says_what_is_missing_and_refuses_to_start
    ),
    "a_sign_in_starts_with_an_https_address_and_a_code_for_the_person": (
        a_sign_in_starts_with_an_https_address_and_a_code_for_the_person
    ),
    **{
        f"a_sign_in_that_is_not_approved_lists_no_accounts[{answer}]": _not_approved(answer, state)
        for answer, state in (
            (GitHostAnswer.WAITING, "waiting"),
            (GitHostAnswer.SLOW_DOWN, "slow_down"),
            (GitHostAnswer.DENIED, "refused"),
            (GitHostAnswer.EXPIRED, "expired"),
        )
    },
    "an_approved_sign_in_lists_the_accounts_with_names_a_helper_may_hold": (
        an_approved_sign_in_lists_the_accounts_with_names_a_helper_may_hold
    ),
    "the_persons_own_token_is_not_part_of_what_a_sign_in_returns": (
        the_persons_own_token_is_not_part_of_what_a_sign_in_returns
    ),
    "repositories_are_listed_by_lowercase_name_in_order": (
        repositories_are_listed_by_lowercase_name_in_order
    ),
    "a_credential_is_issued_for_the_repositories_asked_and_expires_on_its_own[read]": (
        _credential("read")
    ),
    "a_credential_is_issued_for_the_repositories_asked_and_expires_on_its_own[write]": (
        _credential("write")
    ),
    **{
        f"a_failure_is_a_git_host_exception_that_repeats_no_code_or_token[{answer}]": _failure(
            answer, failure
        )
        for answer, failure in (
            (GitHostAnswer.ACCOUNT_GONE, GitHostFailure.REFUSED),
            (GitHostAnswer.UNAVAILABLE, GitHostFailure.UNAVAILABLE),
            (GitHostAnswer.UNREACHABLE, GitHostFailure.UNAVAILABLE),
            (GitHostAnswer.MALFORMED, GitHostFailure.MALFORMED),
        )
    },
}
"""Scenarios every git host is asked."""

WITH_TOKENS: dict[str, Check] = {
    "a_token_lists_its_owner_first_then_every_account_it_reaches_with_names_a_helper_may_hold": (
        a_token_lists_its_owner_first_then_every_account_it_reaches_with_names_a_helper_may_hold
    ),
    "a_host_whose_app_is_not_set_up_still_checks_a_token": (
        a_host_whose_app_is_not_set_up_still_checks_a_token
    ),
    "a_token_lists_the_repositories_of_one_owner_by_lowercase_name_in_order": (
        a_token_lists_the_repositories_of_one_owner_by_lowercase_name_in_order
    ),
    "a_token_that_may_not_list_organizations_still_finds_the_owners_of_its_repositories": (
        a_token_that_may_not_list_organizations_still_finds_the_owners_of_its_repositories
    ),
    **{
        f"a_token_failure_is_a_git_host_exception_that_repeats_no_token[{answer}]": _token_failure(
            answer, failure
        )
        for answer, failure in (
            (GitHostAnswer.TOKEN_REFUSED, GitHostFailure.REFUSED),
            (GitHostAnswer.UNAVAILABLE, GitHostFailure.UNAVAILABLE),
            (GitHostAnswer.UNREACHABLE, GitHostFailure.UNAVAILABLE),
            (GitHostAnswer.MALFORMED, GitHostFailure.MALFORMED),
        )
    },
}
"""Scenarios a host that claims ``accepts_tokens`` is asked."""

WITHOUT_TOKENS: dict[str, Check] = {
    "a_host_that_does_not_accept_tokens_refuses_one": a_host_that_does_not_accept_tokens_refuses_one,
}
"""Scenarios a host that does not claim ``accepts_tokens`` is asked."""

CHECKS: dict[str, Check] = {**ALWAYS, **WITH_TOKENS, **WITHOUT_TOKENS}


def scenarios_for(accepts_tokens: bool) -> list[str]:
    """The scenarios a host is asked: every one, and those of its token claim either way."""
    return [*ALWAYS, *(WITH_TOKENS if accepts_tokens else WITHOUT_TOKENS)]
