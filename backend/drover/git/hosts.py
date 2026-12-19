from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Literal, Protocol


class GitHostFailure(StrEnum):
    """Why a git host call failed (src/Drover.Domain/Git/GitHostFailure.cs)."""

    NOT_SET_UP = "not_set_up"
    """The operator has not set this host up on the server."""
    UNAVAILABLE = "unavailable"
    """The host is down, busy, slow, or could not be reached. Trying later may work."""
    REFUSED = "refused"
    """The host refused: the account is gone, the server's access to it was removed, or a
    repository is not reachable."""
    MALFORMED = "malformed"
    """The answer was not the shape the adapter reads."""


class GitHostError(RuntimeError):
    """A git host call that failed. The message is shown to people: it never repeats a code, a
    token or the host's answer."""

    def __init__(
        self,
        message: str,
        *,
        unavailable: bool = False,
        failure: GitHostFailure | None = None,
    ) -> None:
        super().__init__(message)
        self.failure = failure or (
            GitHostFailure.UNAVAILABLE if unavailable else GitHostFailure.REFUSED
        )
        self.unavailable = self.failure is GitHostFailure.UNAVAILABLE


@dataclass(frozen=True, slots=True)
class HostAccount:
    id: str
    login: str
    kind: Literal["user", "organization"]


@dataclass(frozen=True, slots=True)
class SignInStep:
    verification_address: str
    user_code: str
    device_code: str
    interval: timedelta
    lifetime: timedelta


@dataclass(frozen=True, slots=True)
class SignInPoll:
    state: Literal["waiting", "slow_down", "done", "refused", "expired"]
    accounts: tuple[HostAccount, ...] = ()


@dataclass(frozen=True, slots=True)
class Repository:
    name: str
    private: bool


class GitHost(Protocol):
    kind: str
    display_name: str
    git_host: str
    setup_problem: str | None
    install_address: str | None
    accepts_tokens: bool

    async def begin_sign_in(self) -> SignInStep: ...

    async def poll_sign_in(self, device_code: str) -> SignInPoll: ...

    async def list_token_accounts(self, token: str) -> tuple[HostAccount, ...]: ...

    async def list_repositories(
        self, account_id: str, token: str | None
    ) -> tuple[Repository, ...]: ...
