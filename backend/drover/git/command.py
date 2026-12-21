"""Git credentials for one sandbox command: who gets which, and the environment that carries them.

Nothing is written to the sandbox's files. The values live in one process's environment and end
with it. A credential is never stored, logged, put in an exception, or returned by an endpoint.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol, cast
from uuid import UUID

from drover.git.hosts import GitHostError
from drover.redaction import MARK
from drover.vault import Vault

USER_VARIABLE_PREFIX = "DROVER_GIT_USER_"
TOKEN_VARIABLE_PREFIX = "DROVER_GIT_TOKEN_"  # noqa: S105 -- a variable name, not a value.
TOKEN_KIND = "git_token"  # noqa: S105 -- a vault kind, not a value.

# A cached credential with less than this left is replaced, so none runs out under a long command.
REUSE_MARGIN_SECONDS = 20 * 60
# When a personal token's credential is said to end. The token does not expire on its own.
_TOKEN_CREDENTIAL_SECONDS = 60 * 60
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
_LOGIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38})")
_SHARED = UUID(int=0)
_REMEMBERED_BOTS = 4096
_REMEMBERED_PER_BOT = 32
_LOG = logging.getLogger(__name__)
# Same filter as a bot's sandbox.run: a personal token is selected only for the person
# who connected it. $1 bot, $2 space, $3 that person.
_GRANTED = """
SELECT jsonb_agg(jsonb_build_object(
         'id',a.id,'host',a.host,'external_id',a.external_id,
         'login',a.login,'access',g.access,'repositories',g.repositories,
         'uses_token',a.token_secret_id IS NOT NULL,'secret',k.id,
         'audience',k.audience_user_id,
         'sealed',encode(k.ciphertext,'base64'))
       ORDER BY a.host,a.login)
  FROM git_access g
  JOIN git_accounts a ON a.space_id=g.space_id AND a.id=g.git_account_id
  LEFT JOIN secrets k ON k.space_id=a.space_id AND k.id=a.token_secret_id
   AND k.kind='git_token'
   AND (NOT a.token_is_personal OR a.connected_by_user_id=$3)
   AND k.audience_user_id=CASE WHEN a.token_is_personal THEN $3
     ELSE '00000000-0000-0000-0000-000000000000'::uuid END
 WHERE g.bot_id=$1 AND g.space_id=$2
"""


class _GrantedRows(Protocol):
    async def fetchval(self, query: str, *args: object) -> object: ...


@dataclass(frozen=True, slots=True)
class GitCredential:
    username: str
    password: str = field(repr=False)
    expires_at: float
    """Seconds since the epoch."""


@dataclass(frozen=True, slots=True)
class GitCommandCredential:
    host: str
    owner: str
    credential: GitCredential


@dataclass(frozen=True, slots=True)
class GitCommandAccess:
    environment: dict[str, str] = field(default_factory=dict, repr=False)
    secrets: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class GrantedAccount:
    """One account a bot was given, as read in the call's own transaction."""

    id: UUID
    host: str
    external_id: str
    login: str
    access: Literal["read", "write"]
    repositories: tuple[str, ...]
    uses_token: bool
    token: str | None = field(default=None, repr=False)


class CredentialIssuer(Protocol):
    kind: str
    git_host: str
    setup_problem: str | None

    async def issue_credential(
        self, account_id: str, repositories: Sequence[str], access: Literal["read", "write"]
    ) -> GitCredential: ...


def build_environment(credentials: Sequence[GitCommandCredential]) -> dict[str, str]:
    """The environment that lets git use these credentials, through its own settings and a helper.

    The helper picks a credential by the request's host and the first part of its path, the
    owner, so two accounts on one host stay apart. Hosts and owners hold no character a shell
    gives meaning to; the secret values are read from variables, never written into the helper.
    """
    if not credentials:
        return {}
    for credential in credentials:
        if not _HOST.fullmatch(credential.host) or not _LOGIN.fullmatch(credential.owner):
            raise ValueError("A git host or owner name is not one the credential helper may hold.")
    environment = {"GIT_TERMINAL_PROMPT": "0"}
    helper = _helper(credentials)
    settings: list[tuple[str, str]] = []
    for host in dict.fromkeys(credential.host for credential in credentials):
        # An empty helper first clears any helper the sandbox already has for this host.
        settings.append((f"credential.https://{host}.helper", ""))
        settings.append((f"credential.https://{host}.helper", helper))
        settings.append((f"credential.https://{host}.useHttpPath", "true"))
    environment["GIT_CONFIG_COUNT"] = str(len(settings))
    for index, (key, value) in enumerate(settings):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    for index, credential in enumerate(credentials, 1):
        environment[f"{USER_VARIABLE_PREFIX}{index}"] = credential.credential.username
        environment[f"{TOKEN_VARIABLE_PREFIX}{index}"] = credential.credential.password
    return environment


def _helper(credentials: Sequence[GitCommandCredential]) -> str:
    choices = " ".join(
        f"{credential.host}/{credential.owner}) printf 'username=%s\\npassword=%s\\n' "
        f'"${USER_VARIABLE_PREFIX}{index}" "${TOKEN_VARIABLE_PREFIX}{index}";;'
        for index, credential in enumerate(credentials, 1)
    )
    return " ".join(
        (
            '!f() { test "$1" = get || return 0; h=; p=;',
            (
                'while IFS= read -r l && [ -n "$l" ]; do case "$l" in host=*) h="${l#host=}";; '
                'path=*) p="${l#path=}";; esac; done;'
            ),
            "o=$(printf '%s' \"${p%%/*}\" | tr '[:upper:]' '[:lower:]');",
            f'case "$h/$o" in {choices} esac; }}; f',
        )
    )


def scrub(data: bytes, secrets: Iterable[str], *, cut: bool = False) -> bytes:
    """The bytes with every whole occurrence of each secret replaced, the longest first.

    `cut` says the bytes were cut short at a limit. The end that could be the start of a secret
    is then dropped too, so half of one is never kept.
    """
    values = sorted({secret.encode() for secret in secrets if secret}, key=len, reverse=True)
    if not values:
        return data
    mark = MARK.encode()
    for value in values:
        if value in data:
            data = data.replace(value, mark)
    if cut:
        longest = min(len(data), len(values[0]) - 1)
        for size in range(longest, 0, -1):
            tail = data[-size:]
            if any(value.startswith(tail) for value in values):
                return data[:-size]
    return data


class GitCommands:
    """Gives a bot's sandbox command its git credentials.

    A credential is issued per bot, account, access level and repository list, and reused while
    it has more than the reuse margin left, so a burst of commands asks the host once. Access
    is read with every command, and the cache key holds what was granted, so a bot whose access
    changed gets the new answer on its next command. A personal access token asks no host: it
    is opened from the row the command's own transaction read, and is itself the credential.
    """

    def __init__(
        self,
        hosts: Sequence[CredentialIssuer] | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._hosts = hosts
        self._clock = clock
        self._issued: dict[str, GitCredential] = {}
        self._delivered: OrderedDict[tuple[UUID, UUID], dict[str, None]] = OrderedDict()

    def granted(self, vault: Vault, space: UUID, raw: object) -> tuple[GrantedAccount, ...]:
        """Read the rows the command's transaction selected. Opens tokens; asks no host."""
        if raw is None:
            return ()
        rows = json.loads(raw) if isinstance(raw, str) else raw
        found: list[GrantedAccount] = []
        for row in cast("list[dict[str, object]]", rows):
            identifier = UUID(str(row["id"]))
            token: str | None = None
            if row["sealed"] is not None:
                try:
                    token = vault.open(
                        space,
                        UUID(str(row["secret"])),
                        UUID(str(row["audience"])),
                        TOKEN_KIND,
                        base64.b64decode(str(row["sealed"])),
                    )
                except ValueError:
                    _LOG.warning(
                        "The token of git account %s cannot be read, so its bots get no "
                        "credential for it",
                        identifier,
                    )
            found.append(
                GrantedAccount(
                    identifier,
                    str(row["host"]),
                    str(row["external_id"]),
                    str(row["login"]),
                    "write" if row["access"] == "write" else "read",
                    tuple(str(name) for name in cast("list[object]", row["repositories"])),
                    row["uses_token"] is True,
                    token,
                )
            )
        return tuple(found)

    async def load_granted(
        self,
        connection: _GrantedRows,
        vault: Vault,
        space: UUID,
        bot: UUID,
        user: UUID,
    ) -> tuple[GrantedAccount, ...]:
        """The accounts this bot may use for a command this person started. Asks no host."""
        raw = await connection.fetchval(_GRANTED, bot, space, user)
        return self.granted(vault, space, raw)

    async def for_command(
        self, space: UUID, bot: UUID, granted: Sequence[GrantedAccount]
    ) -> GitCommandAccess:
        """The git environment for one command. Call outside any transaction: it may ask a host.

        An account its host cannot serve right now is left out, and git then asks for that
        account as it would with no access; the command itself still runs.
        """
        if not granted:
            return GitCommandAccess()
        now = self._clock()
        for key in [key for key, kept in self._issued.items() if kept.expires_at <= now]:
            del self._issued[key]
        credentials: list[GitCommandCredential] = []
        for account in granted:
            host = self._host(account.host)
            if host is None:
                continue
            if account.uses_token:
                if account.token is not None:
                    credentials.append(
                        GitCommandCredential(
                            host.git_host,
                            account.login,
                            GitCredential(
                                account.login, account.token, now + _TOKEN_CREDENTIAL_SECONDS
                            ),
                        )
                    )
            elif host.setup_problem is None:
                issued = await self._credential(space, bot, host, account)
                if issued is not None:
                    credentials.append(GitCommandCredential(host.git_host, account.login, issued))
        try:
            environment = build_environment(credentials)
        except ValueError:
            _LOG.warning("A git host or account name of bot %s is not one git may be given", bot)
            return GitCommandAccess()
        secrets = tuple(credential.credential.password for credential in credentials)
        self._remember(space, bot, secrets)
        return GitCommandAccess(environment, secrets)

    def delivered(self, space: UUID, bot: UUID) -> tuple[str, ...]:
        """The credentials this process has put in the bot's commands, to scrub from what it reads."""
        return tuple(self._delivered.get((space, bot), ()))

    def _remember(self, space: UUID, bot: UUID, secrets: Sequence[str]) -> None:
        if not secrets:
            return
        kept = self._delivered.setdefault((space, bot), {})
        for secret in secrets:
            kept.pop(secret, None)
            kept[secret] = None
        while len(kept) > _REMEMBERED_PER_BOT:
            del kept[next(iter(kept))]
        self._delivered.move_to_end((space, bot))
        while len(self._delivered) > _REMEMBERED_BOTS:
            self._delivered.popitem(last=False)

    def _host(self, kind: str) -> CredentialIssuer | None:
        if self._hosts is None:
            from drover.git.github import GitHubHost

            try:
                self._hosts = (GitHubHost(),)
            except (OSError, ValueError):
                _LOG.exception("This server's git host settings cannot be read")
                self._hosts = ()
        return next((host for host in self._hosts if host.kind == kind), None)

    async def _credential(
        self, space: UUID, bot: UUID, host: CredentialIssuer, account: GrantedAccount
    ) -> GitCredential | None:
        key = "|".join(
            (
                str(space),
                str(account.id),
                account.external_id,
                str(bot),
                account.access,
                ",".join(account.repositories),
            )
        )
        cached = self._issued.get(key)
        if cached is not None and cached.expires_at - self._clock() > REUSE_MARGIN_SECONDS:
            return cached
        try:
            credential = await host.issue_credential(
                account.external_id, account.repositories, account.access
            )
        except GitHostError as failure:
            _LOG.warning(
                "No %s credential for git account %s and bot %s: %s",
                host.kind,
                account.id,
                bot,
                "unavailable" if failure.unavailable else "refused",
            )
            return None
        self._issued[key] = credential
        return credential
