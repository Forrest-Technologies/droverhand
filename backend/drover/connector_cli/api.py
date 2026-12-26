"""The connector's side of /api/connector/*: pairing, refresh, state, and the job channel."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol, Self

import aiohttp

from drover.connector_cli.errors import (
    ConnectorRefusedError,
    ConnectorRemovedError,
    ServerUnreachableError,
)
from drover.connector_cli.http import is_loopback, origin_host
from drover.connector_cli.models import (
    ConnectorCredential,
    JobAssignment,
    JobOutcome,
    json_bytes,
    json_object,
)
from drover.providers.transport import guarded_connector, outbound_host

REFRESH_MARGIN: Final = timedelta(minutes=2)
UNREACHABLE_SENTENCE: Final = (
    "The server could not be reached. Check this computer's connection, then try again. "
    "Computer sharing does not use a proxy, so it does not work on a network that needs one."
)
FORGOTTEN_SENTENCE: Final = (
    "This computer forgot its pairing, but the server could not be told. "
    "Remove this computer under Computers too."
)
# The server answers a claim within 25 seconds and everything else at once. Without a limit, a
# connection that died while this computer slept would be waited for until someone stops sharing.
ANSWER_SECONDS: Final = 40.0
CONNECT_SECONDS: Final = 15.0


class Clock(Protocol):
    def __call__(self) -> datetime: ...


def utcnow() -> datetime:
    return datetime.now(UTC)


class ConnectorApi:
    """Every exchange with the server is a request this computer makes."""

    def __init__(
        self,
        origin: str,
        tokens: TokenStoreLike,
        *,
        clock: Clock = utcnow,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._origin = origin
        self._tokens = tokens
        self._clock = clock
        self._session = session
        self._owns_session = session is None
        self._access_token: str | None = None
        self._access_expires_at: datetime | None = None
        self._refreshing = asyncio.Lock()

    @property
    def origin(self) -> str:
        return self._origin

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_error: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    async def _client(self) -> aiohttp.ClientSession:
        if self._session is None:
            # The server is the one the person signed in to or typed, so it may be on their own
            # network or VPN. Every request goes to this origin, and no redirect is followed.
            allow_local = is_loopback(origin_host(self._origin))
            try:
                outbound_host(self._origin, allow_private_network=allow_local, own_server=True)
            except (ValueError, ConnectionError) as error:
                raise ConnectorRefusedError("Check the server address and try again.") from error
            self._session = aiohttp.ClientSession(
                connector=guarded_connector(allow_private_network=allow_local, own_server=True),
                timeout=aiohttp.ClientTimeout(
                    total=None, sock_connect=CONNECT_SECONDS, sock_read=ANSWER_SECONDS
                ),
                cookie_jar=aiohttp.CookieJar(unsafe=False),
            )
            self._owns_session = True
        return self._session

    async def pair(
        self,
        code: str,
        name: str,
        platform: str,
        version: str | None = None,
    ) -> ConnectorCredential:
        body: dict[str, object] = {
            "code": code.strip().upper(),
            "name": name,
            "platform": platform,
        }
        if version is not None:
            body["version"] = version
        try:
            status, raw = await self._plain_request("POST", "/api/connector/pair", body)
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            raise ConnectorRefusedError(UNREACHABLE_SENTENCE) from error
        if not 200 <= status < 300:
            if status == 401:
                raise ConnectorRefusedError(
                    "That code is wrong or has run out. Pair this computer again with a new one."
                )
            if status == 429:
                raise ConnectorRefusedError("Too many tries. Wait a minute, then try again.")
            if status == 400:
                raise ConnectorRefusedError(
                    _problem_title(raw) or "The server refused to pair this computer."
                )
            raise ConnectorRefusedError(f"The server answered {status}. Try again in a moment.")
        value = json_object(json_bytes(raw))
        try:
            refresh = _required_str(value, "refreshToken")
            connector_id = str(_required(value, "connectorId"))
            connector_name = _required_str(value, "connectorName")
            account_name = _required_str(value, "accountName")
            space_name = _required_str(value, "spaceName")
            _required_str(value, "accessToken")
            expires = value["expiresIn"]
            if not isinstance(expires, (int, float)) or isinstance(expires, bool):
                raise ConnectorRefusedError("The server's answer was not what a pairing returns.")
        except (KeyError, TypeError, ValueError) as error:
            raise ConnectorRefusedError(
                "The server's answer was not what a pairing returns."
            ) from error
        credential = ConnectorCredential(
            origin=self._origin,
            refresh_token=refresh,
            connector_id=connector_id,
            connector_name=connector_name,
            account_name=account_name,
            space_name=space_name,
        )
        await self._tokens.save(credential)
        return credential

    async def remove_self(self) -> None:
        """Forgets the pairing here in any case, so that a server that is gone does not hold it."""
        try:
            status, _ = await self._send("DELETE", "/api/connector")
        except ConnectorRemovedError:
            return
        except (ConnectorRefusedError, aiohttp.ClientError, TimeoutError, OSError) as error:
            raise ConnectorRefusedError(FORGOTTEN_SENTENCE) from error
        finally:
            await self._tokens.delete()
        if not 200 <= status < 300:
            raise ConnectorRefusedError(FORGOTTEN_SENTENCE)

    async def send_state(self, state: dict[str, object]) -> None:
        status, raw = await self._send("PUT", "/api/connector/state", state)
        if not 200 <= status < 300:
            raise ConnectorRefusedError(
                _problem_title(raw) or f"The server refused this computer's state ({status})."
            )

    async def claim(self) -> JobAssignment | None:
        status, raw = await self._send("POST", "/api/connector/jobs/claim")
        if status == 204:
            return None
        if status != 200:
            raise ServerUnreachableError(_later(status, raw))
        value = json_object(json_bytes(raw))
        try:
            job_id = str(_required(value, "id"))
            claim_id = str(_required(value, "claimId"))
            kind = _required_str(value, "kind")
            request = value.get("request", {})
            unattended = _required_bool(value, "unattended")
            shared = _required_bool(value, "shared")
            lease = value.get("leaseExpiresAt")
            lease_expires_at: datetime | None = None
            if isinstance(lease, str):
                lease_expires_at = datetime.fromisoformat(lease)
        except (KeyError, TypeError, ValueError) as error:
            raise ConnectorRefusedError(
                "The server's answer was not what a claim returns."
            ) from error
        return JobAssignment(
            id=job_id,
            claim_id=claim_id,
            kind=kind,
            request=request,
            unattended=unattended,
            shared=shared,
            lease_expires_at=lease_expires_at,
        )

    async def heartbeat(self, job: JobAssignment) -> bool:
        status, raw = await self._send(
            "POST",
            f"/api/connector/jobs/{job.id}/heartbeat",
            {"claimId": job.claim_id},
        )
        if status != 200:
            return False
        value = json_object(json_bytes(raw))
        cancel = value.get("cancel")
        return cancel is False

    async def output(self, job: JobAssignment, stream: str, text: str) -> bool:
        status, _ = await self._send(
            "POST",
            f"/api/connector/jobs/{job.id}/output",
            {"claimId": job.claim_id, "stream": stream, "text": text},
        )
        return 200 <= status < 300

    async def result(self, job: JobAssignment, outcome: JobOutcome) -> None:
        body: dict[str, object] = {
            "claimId": job.claim_id,
            "result": outcome.result,
            "isError": outcome.is_error,
        }
        if outcome.picture is not None:
            body["picture"] = base64.b64encode(outcome.picture).decode("ascii")
        await self._send("POST", f"/api/connector/jobs/{job.id}/result", body)

    async def frame(self, job: JobAssignment, picture: bytes) -> None:
        """Sends what the person's conversation shows of a step. The bot never gets it.

        It is one try with the token at hand. A picture is never a reason to renew the pairing of
        this computer or to forget it.
        """
        if self._access_token is None:
            return
        body = {
            "claimId": job.claim_id,
            "picture": base64.b64encode(picture).decode("ascii"),
        }
        await self._plain_request(
            "POST",
            f"/api/connector/jobs/{job.id}/frame",
            body,
            headers={"Authorization": f"Bearer {self._access_token}"},
        )

    async def refresh(self, *, force: bool = True) -> None:
        async with self._refreshing:
            if (
                not force
                and self._access_token is not None
                and self._access_expires_at is not None
                and self._clock() < self._access_expires_at - REFRESH_MARGIN
            ):
                return
            await self._refresh_locked()

    async def _refresh_after_unauthorized(self, failed_token: str | None) -> None:
        async with self._refreshing:
            if self._access_token is not None and self._access_token != failed_token:
                return
            await self._refresh_locked()

    async def _refresh_locked(self) -> None:
        credential = await self._tokens.load()
        if credential is None:
            raise ConnectorRemovedError()
        if credential.origin != self._origin:
            raise ConnectorRefusedError("The saved pairing belongs to another server.")
        try:
            status, raw = await self._plain_request(
                "POST",
                "/api/connector/refresh",
                {"refreshToken": credential.refresh_token},
            )
        except (aiohttp.ClientError, TimeoutError, OSError) as error:
            raise ServerUnreachableError(UNREACHABLE_SENTENCE) from error
        if status == 401:
            raise ConnectorRemovedError()
        if _is_later(status):
            raise ServerUnreachableError(_later(status, raw))
        if not 200 <= status < 300:
            raise ConnectorRefusedError(
                _problem_title(raw)
                or f"The server refused to refresh this computer's connection ({status})."
            )
        value = json_object(json_bytes(raw))
        try:
            access = _required_str(value, "accessToken")
            refresh = _required_str(value, "refreshToken")
            expires = value["expiresIn"]
            if not isinstance(expires, int) or isinstance(expires, bool) or expires <= 0:
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise ConnectorRefusedError(
                "The server's answer was not what a refresh returns."
            ) from error
        rotated = replace(credential, refresh_token=refresh)
        await self._tokens.save(rotated)
        self._access_token = access
        self._access_expires_at = self._clock() + timedelta(seconds=expires)

    async def _ensure_access(self) -> None:
        if (
            self._access_token is None
            or self._access_expires_at is None
            or self._clock() >= self._access_expires_at - REFRESH_MARGIN
        ):
            await self.refresh(force=False)

    async def _send(self, method: str, path: str, body: object | None = None) -> tuple[int, bytes]:
        await self._ensure_access()
        for attempt in range(2):
            used = self._access_token
            headers = {"Authorization": f"Bearer {used}"}
            status, raw = await self._plain_request(method, path, body, headers=headers)
            if _is_later(status):
                raise ServerUnreachableError(_later(status, raw))
            if status != 401:
                return status, raw
            if attempt == 0:
                await self._refresh_after_unauthorized(used)
        # The refresh worked, so the server still knows this computer. If it was removed since, the
        # next refresh says so.
        self._access_token = None
        raise ServerUnreachableError("The server did not take this computer's new token.")

    async def _plain_request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes]:
        session = await self._client()
        async with session.request(
            method,
            f"{self._origin}{path}",
            json=body,
            headers=headers,
            allow_redirects=False,
        ) as response:
            raw = await response.read()
            return response.status, raw


def _is_later(status: int) -> bool:
    """The server is busy, starting or behind something that cannot reach it."""
    return status == 429 or status >= 500


def _later(status: int, raw: bytes) -> str:
    return _problem_title(raw) or f"The server answered {status}. Try again in a moment."


def _problem_title(raw: bytes) -> str | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(value, dict):
        return None
    title = value.get("title")
    return title if isinstance(title, str) and title else None


def _required(value: dict[str, object], key: str) -> object:
    item = value[key]
    if item is None:
        raise ValueError(key)
    return item


def _required_bool(value: dict[str, object], key: str) -> bool:
    item = value[key]
    if not isinstance(item, bool):
        raise TypeError(key)
    return item


def _required_str(value: dict[str, object], key: str) -> str:
    item = value[key]
    if not isinstance(item, str) or not item:
        raise ValueError(key)
    return item


class TokenStoreLike(Protocol):
    async def load(self) -> ConnectorCredential | None: ...

    async def save(self, credential: ConnectorCredential) -> None: ...

    async def delete(self) -> None: ...
