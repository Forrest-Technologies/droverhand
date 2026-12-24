from __future__ import annotations

import base64
import json
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cached_property
from typing import Literal
from urllib.parse import quote, urljoin, urlsplit

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from drover.git.command import GitCredential
from drover.git.hosts import (
    GitHostError,
    GitHostFailure,
    HostAccount,
    Repository,
    SignInPoll,
    SignInStep,
)
from drover.providers.transport import guarded_connector, outbound_host

_MAX_ANSWER = 1024 * 1024
_LOGIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38})")
_UNREADABLE = "GitHub answered in a way this server does not read."
_UNREACHABLE = "GitHub could not be reached just now. Try again shortly."
_PAGE_SIZE = 100
_MAX_PAGES = 10


@dataclass(frozen=True, slots=True)
class GitHubSettings:
    client_id: str = ""
    private_key: str = ""
    app_slug: str = ""
    web_address: str = "https://github.com/"
    api_address: str = "https://api.github.com/"
    git_host: str = "github.com"

    @classmethod
    def from_environment(cls) -> GitHubSettings:
        prefix = "DROVER__GIT__GITHUB__"
        key = os.environ.get(f"{prefix}PRIVATEKEY", "")
        key_file = os.environ.get(f"{prefix}PRIVATEKEYFILE", "")
        if not key and key_file:
            with open(key_file, encoding="utf-8") as stream:
                key = stream.read(65537)
            if len(key) > 65536:
                raise ValueError("The GitHub private key file is too large.")
        return cls(
            client_id=os.environ.get(f"{prefix}CLIENTID", ""),
            private_key=key,
            app_slug=os.environ.get(f"{prefix}APPSLUG", ""),
            web_address=os.environ.get(f"{prefix}WEBADDRESS", "https://github.com/"),
            api_address=os.environ.get(f"{prefix}APIADDRESS", "https://api.github.com/"),
            git_host=os.environ.get(f"{prefix}GITHOST", "github.com"),
        )


class GitHubHost:
    kind = "github"
    display_name = "GitHub"
    accepts_tokens = True

    def __init__(self, settings: GitHubSettings | None = None) -> None:
        self._settings = settings or GitHubSettings.from_environment()
        # GitHub's own addresses are public. A private address is reachable only when the
        # operator named another host (their own GitHub server) in the settings.
        defaults = GitHubSettings()
        self._allow_private = (self._settings.web_address, self._settings.api_address) != (
            defaults.web_address,
            defaults.api_address,
        )
        self._validate_address(self._settings.web_address)
        self._validate_address(self._settings.api_address)
        self.git_host = self._settings.git_host
        self.setup_problem = (
            None
            if self._settings.client_id and self._settings.private_key and self._settings.app_slug
            else "This server has no GitHub app yet. Its operator registers one "
            "and sets its client id and private key, as the self-hosting guide describes."
        )
        self.install_address = (
            urljoin(
                self._settings.web_address,
                f"apps/{quote(self._settings.app_slug, safe='')}/installations/new",
            )
            if self._settings.app_slug
            else None
        )

    async def begin_sign_in(self) -> SignInStep:
        self._ready()
        value = await self._request(
            "POST",
            urljoin(self._settings.web_address, "login/device/code"),
            form={"client_id": self._settings.client_id},
        )
        device = self._text(value, "device_code")
        user = self._text(value, "user_code")
        address = self._text(value, "verification_uri")
        expires = value.get("expires_in")
        interval = value.get("interval", 5)
        if (
            not device
            or not user
            or not address
            or not isinstance(expires, int)
            or not isinstance(interval, int)
            or urlsplit(address).scheme != "https"
        ):
            raise _malformed()
        return SignInStep(
            address,
            user,
            device,
            timedelta(seconds=max(1, min(interval, 60))),
            timedelta(seconds=max(60, min(expires, 900))),
        )

    async def poll_sign_in(self, device_code: str) -> SignInPoll:
        self._ready()
        value = await self._request(
            "POST",
            urljoin(self._settings.web_address, "login/oauth/access_token"),
            form={
                "client_id": self._settings.client_id,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        )
        error = value.get("error")
        if error in {"authorization_pending", "slow_down", "expired_token"}:
            states: dict[str, Literal["waiting", "slow_down", "expired"]] = {
                "authorization_pending": "waiting",
                "slow_down": "slow_down",
                "expired_token": "expired",
            }
            return SignInPoll(states[str(error)])
        if error:
            return SignInPoll("refused")
        token = self._text(value, "access_token")
        if not token:
            raise _malformed()
        accounts = await self._installations(token)
        return SignInPoll("done", accounts)

    async def list_token_accounts(self, token: str) -> tuple[HostAccount, ...]:
        me = await self._request("GET", self._api("user"), token=token, by_token=True)
        own = self._login(me.get("login"))
        if own is None:
            raise _malformed()
        accounts: dict[str, Literal["user", "organization"]] = {own: "user"}
        try:
            for item in await self._pages("user/orgs", token, by_token=True):
                login = self._login(item.get("login"))
                if login:
                    accounts[login] = "organization"
        except GitHostError as error:
            # A token that may not list organizations (a fine-grained one) still reaches the
            # owners of the repositories it was given, read next.
            if error.failure is not GitHostFailure.REFUSED:
                raise
        for item in await self._pages("user/repos", token, by_token=True):
            owner = item.get("owner")
            login = self._login(owner.get("login")) if isinstance(owner, dict) else None
            if login:
                accounts.setdefault(login, "organization")
        return tuple(
            HostAccount(f"token:{login}", login, kind)
            for login, kind in sorted(accounts.items(), key=lambda item: (item[0] != own, item[0]))
        )

    async def list_repositories(self, account_id: str, token: str | None) -> tuple[Repository, ...]:
        if token is not None:
            login = account_id.removeprefix("token:")
            items = await self._pages("user/repos", token, by_token=True)
            return self._repositories(items, login)
        credential = await self._installation_token(account_id)
        items = await self._pages("installation/repositories", credential, member="repositories")
        return self._repositories(items, None)

    async def _installations(self, token: str) -> tuple[HostAccount, ...]:
        items = await self._pages("user/installations", token, member="installations")
        accounts: list[HostAccount] = []
        for item in items:
            identifier = item.get("id")
            owner = item.get("account")
            login = self._login(owner.get("login")) if isinstance(owner, dict) else None
            if isinstance(identifier, int) and login and isinstance(owner, dict):
                kind: Literal["user", "organization"] = (
                    "organization" if owner.get("type") == "Organization" else "user"
                )
                accounts.append(HostAccount(str(identifier), login, kind))
        return tuple(sorted(accounts, key=lambda item: item.login))

    async def issue_credential(
        self, account_id: str, repositories: Sequence[str], access: Literal["read", "write"]
    ) -> GitCredential:
        """A short-lived credential for one bot: no wider than its access and repository list."""
        permissions = (
            {"contents": "write", "pull_requests": "write", "metadata": "read"}
            if access == "write"
            else {"contents": "read", "metadata": "read"}
        )
        body: dict[str, object] = {"permissions": permissions}
        if repositories:
            body["repositories"] = list(repositories)
        return await self._installation_credential(account_id, body)

    async def _installation_token(self, account_id: str) -> str:
        return (await self._installation_credential(account_id, None)).password

    async def _installation_credential(
        self, account_id: str, body: dict[str, object] | None
    ) -> GitCredential:
        self._ready()
        if not account_id.isascii() or not account_id.isdigit():
            raise GitHostError(
                "That account is not one this server connected.", failure=GitHostFailure.REFUSED
            )
        value = await self._request(
            "POST",
            self._api(f"app/installations/{int(account_id)}/access_tokens"),
            token=self._app_jwt(),
            payload=body,
        )
        token = self._text(value, "token")
        try:
            expires = datetime.fromisoformat(self._text(value, "expires_at") or "")
        except ValueError:
            expires = None
        if not token or expires is None:
            raise _malformed()
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return GitCredential("x-access-token", token, expires.timestamp())

    async def _pages(
        self, path: str, token: str, *, member: str | None = None, by_token: bool = False
    ) -> list[dict[str, object]]:
        found: list[dict[str, object]] = []
        separator = "&" if "?" in path else "?"
        for page in range(1, _MAX_PAGES + 1):
            value = await self._request(
                "GET",
                self._api(f"{path}{separator}per_page={_PAGE_SIZE}&page={page}"),
                token=token,
                by_token=by_token,
            )
            raw = value.get(member) if member else value.get("__array__")
            if not isinstance(raw, list):
                raise _malformed()
            items = [item for item in raw if isinstance(item, dict)]
            found.extend(items)
            if len(raw) < _PAGE_SIZE:
                break
        return found

    async def _request(
        self,
        method: str,
        address: str,
        *,
        token: str | None = None,
        form: dict[str, str] | None = None,
        payload: dict[str, object] | None = None,
        by_token: bool = False,
    ) -> dict[str, object]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "DroverHand",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with (
                aiohttp.ClientSession(
                    connector=guarded_connector(self._allow_private, limit=4),
                    cookie_jar=aiohttp.DummyCookieJar(),
                    timeout=timeout,
                    headers=headers,
                    trust_env=False,
                ) as session,
                session.request(
                    method, address, data=form, json=payload, allow_redirects=False
                ) as response,
            ):
                failure = _status_failure(response.status, by_token)
                if failure is not None:
                    raise failure
                body = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    body.extend(chunk)
                    if len(body) > _MAX_ANSWER:
                        raise _malformed()
        except (aiohttp.ClientError, TimeoutError) as error:
            raise GitHostError(_UNREACHABLE, failure=GitHostFailure.UNAVAILABLE) from error
        try:
            parsed = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise _malformed() from error
        if isinstance(parsed, list):
            return {"__array__": parsed}
        if not isinstance(parsed, dict):
            raise _malformed()
        return parsed

    def _app_jwt(self) -> str:
        self._ready()
        now = int(time.time())
        header = self._b64(
            json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode()
        )
        payload = self._b64(
            json.dumps(
                {"iat": now - 30, "exp": now + 9 * 60, "iss": self._settings.client_id},
                separators=(",", ":"),
            ).encode()
        )
        signed = f"{header}.{payload}".encode()
        try:
            signature = self._app_key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
        except (TypeError, ValueError) as error:
            raise GitHostError(
                "This server's GitHub app key cannot be read. Its operator sets the key again.",
                failure=GitHostFailure.NOT_SET_UP,
            ) from error
        return f"{signed.decode()}.{self._b64(signature)}"

    @cached_property
    def _app_key(self) -> rsa.RSAPrivateKey:
        """Read once: checking the key takes 20 ms of the event loop."""
        key = serialization.load_pem_private_key(self._settings.private_key.encode(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise TypeError("not RSA")
        return key

    def _ready(self) -> None:
        if self.setup_problem:
            raise GitHostError(self.setup_problem, failure=GitHostFailure.NOT_SET_UP)

    def _api(self, path: str) -> str:
        return urljoin(self._settings.api_address, path)

    def _validate_address(self, value: str) -> None:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError(
                "GitHub addresses must be absolute HTTPS addresses without credentials."
            )
        outbound_host(value, allow_private_network=self._allow_private)

    @staticmethod
    def _b64(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode().rstrip("=")

    @staticmethod
    def _text(value: dict[str, object], name: str) -> str | None:
        found = value.get(name)
        return found if isinstance(found, str) and found else None

    @staticmethod
    def _login(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        lowered = value.lower()
        return lowered if _LOGIN.fullmatch(lowered) else None

    @staticmethod
    def _repositories(items: list[dict[str, object]], login: str | None) -> tuple[Repository, ...]:
        found: list[Repository] = []
        for item in items:
            owner = item.get("owner")
            owner_name = owner.get("login") if isinstance(owner, dict) else None
            name = item.get("name")
            if isinstance(name, str) and (
                login is None or str(owner_name).lower() == login.lower()
            ):
                found.append(Repository(name.lower(), item.get("private") is True))
        return tuple(sorted(found, key=lambda item: item.name))


def _malformed() -> GitHostError:
    return GitHostError(_UNREADABLE, failure=GitHostFailure.MALFORMED)


def _status_failure(status: int, by_token: bool) -> GitHostError | None:
    """GitHubHost.Failure: what an answer's status means. Never carries the answer's text."""
    if 200 <= status < 300:
        return None
    if status in (401, 403, 404) and by_token:
        return GitHostError(
            "GitHub did not accept that token. It may be wrong, expired or revoked, "
            "or may not reach what was asked for.",
            failure=GitHostFailure.REFUSED,
        )
    if status in (401, 403, 404):
        return GitHostError(
            "GitHub refused. The app may have been removed from this account, "
            "or no longer reaches that repository.",
            failure=GitHostFailure.REFUSED,
        )
    if status == 422:
        return GitHostError(
            "GitHub refused the repositories or access asked for. Check that the app reaches "
            "each repository and has the permissions the self-hosting guide lists.",
            failure=GitHostFailure.REFUSED,
        )
    if status == 429 or status >= 500:
        return GitHostError(_UNREACHABLE, failure=GitHostFailure.UNAVAILABLE)
    return GitHostError("GitHub refused the request.", failure=GitHostFailure.REFUSED)
