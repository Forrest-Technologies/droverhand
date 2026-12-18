from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal, Protocol


class GitHostError(RuntimeError):
    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable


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
