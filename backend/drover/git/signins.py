from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from drover.git.hosts import GitHost, GitHostError, HostAccount
from drover.ids import uuid7

CHOICE_LIFETIME = timedelta(minutes=10)


@dataclass(slots=True)
class Attempt:
    id: UUID
    space: UUID
    user: UUID
    host: GitHost
    expires: datetime
    state: str = "waiting"
    device_code: str = field(default="", repr=False)
    token: str | None = field(default=None, repr=False)
    accounts: tuple[HostAccount, ...] = ()
    problem: str | None = None
    interval: timedelta = timedelta(seconds=5)
    next_poll: datetime = field(default_factory=lambda: datetime.now(UTC))
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    user_code: str = ""
    verification_address: str = ""


class GitSignIns:
    def __init__(self, hosts: tuple[GitHost, ...]) -> None:
        self.hosts = hosts
        self._attempts: dict[UUID, Attempt] = {}

    def host(self, kind: str) -> GitHost | None:
        return next((host for host in self.hosts if host.kind == kind), None)

    async def begin(self, space: UUID, user: UUID, kind: str) -> Attempt:
        self._sweep()
        host = self.host(kind)
        if host is None:
            raise ValueError("This server does not offer that Git host.")
        if host.setup_problem:
            raise ValueError(host.setup_problem)
        step = await host.begin_sign_in()
        self._replace(space, user, kind)
        now = datetime.now(UTC)
        attempt = Attempt(
            uuid7(),
            space,
            user,
            host,
            now + step.lifetime,
            device_code=step.device_code,
            interval=step.interval,
            next_poll=now + step.interval,
            user_code=step.user_code,
            verification_address=step.verification_address,
        )
        self._attempts[attempt.id] = attempt
        return attempt

    async def check_token(self, space: UUID, user: UUID, kind: str, token: str | None) -> Attempt:
        self._sweep()
        host = self.host(kind)
        if host is None or not host.accepts_tokens:
            raise ValueError("That Git host does not accept personal access tokens.")
        candidate = (token or "").strip()
        if not candidate:
            raise ValueError("Paste a personal access token.")
        if len(candidate) > 255:
            raise ValueError("That is too long to be a personal access token.")
        if any(character.isspace() or ord(character) < 32 for character in candidate):
            raise ValueError(
                "A personal access token has no spaces or line breaks. Paste only the token."
            )
        accounts = await host.list_token_accounts(candidate)
        self._replace(space, user, kind)
        attempt = Attempt(
            uuid7(),
            space,
            user,
            host,
            datetime.now(UTC) + CHOICE_LIFETIME,
            state="done",
            token=candidate,
            accounts=accounts,
        )
        self._attempts[attempt.id] = attempt
        return attempt

    async def check(self, space: UUID, user: UUID, identifier: UUID) -> Attempt | None:
        attempt = self._own(space, user, identifier)
        if attempt is None:
            return None
        async with attempt.lock:
            now = datetime.now(UTC)
            if attempt.state in {"waiting", "slow_down"} and now >= attempt.expires:
                attempt.state = "expired"
                attempt.problem = "The code ran out before it was approved. Start again."
                attempt.device_code = ""
            elif attempt.state in {"waiting", "slow_down"} and now >= attempt.next_poll:
                try:
                    poll = await attempt.host.poll_sign_in(attempt.device_code)
                except GitHostError as error:
                    attempt.problem = str(error)
                    if error.unavailable:
                        attempt.next_poll = now + attempt.interval
                    else:
                        attempt.state = "refused"
                        attempt.device_code = ""
                else:
                    if poll.state == "slow_down":
                        attempt.interval += timedelta(seconds=5)
                        attempt.next_poll = now + attempt.interval
                    elif poll.state == "waiting":
                        attempt.state = "waiting"
                        attempt.next_poll = now + attempt.interval
                    elif poll.state == "done":
                        attempt.state = "done"
                        attempt.accounts = poll.accounts
                        attempt.expires = now + CHOICE_LIFETIME
                        attempt.device_code = ""
                    else:
                        attempt.state = poll.state
                        attempt.problem = (
                            "The sign-in was declined at the host."
                            if poll.state == "refused"
                            else "The code ran out before it was approved. Start again."
                        )
                        attempt.device_code = ""
        return attempt

    def choice(
        self, space: UUID, user: UUID, identifier: UUID, account_id: str
    ) -> tuple[GitHost, HostAccount, str | None] | None:
        attempt = self._own(space, user, identifier)
        if attempt is None or attempt.state != "done":
            return None
        account = next((item for item in attempt.accounts if item.id == account_id), None)
        return (attempt.host, account, attempt.token) if account else None

    def _own(self, space: UUID, user: UUID, identifier: UUID) -> Attempt | None:
        self._sweep()
        attempt = self._attempts.get(identifier)
        return attempt if attempt and attempt.space == space and attempt.user == user else None

    def _replace(self, space: UUID, user: UUID, kind: str) -> None:
        for identifier, attempt in list(self._attempts.items()):
            if attempt.space == space and attempt.user == user and attempt.host.kind == kind:
                del self._attempts[identifier]

    def _sweep(self) -> None:
        now = datetime.now(UTC)
        for identifier, attempt in list(self._attempts.items()):
            if now >= attempt.expires:
                attempt.token = None
                if attempt.state in {"done", "refused", "expired"}:
                    del self._attempts[identifier]
