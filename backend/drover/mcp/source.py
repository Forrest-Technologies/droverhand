"""The MCP tool source: which link a use gets, how long a link is kept, and how a sign-in is kept
working (src/Drover.Adapters.Mcp/McpToolSource.cs and SignIn.cs).

A link is kept per connection and credential, used by every use for that pair while it is open,
closed after ten idle minutes, and opened again when the server says its session is gone. A use
that may ask a person to sign in gets a link of its own and leaves none behind, so no session is
ever shared between two people signing in. ``forget`` closes what is kept for a connection, for
every credential, when its credential, protocol setting or existence changes.

A sign-in's tokens are read and written through the use's own functions (``ToolSignIn``), so each
use sends the tokens of the person it acts for and stores renewed ones as that person. An access
token that ran out, or runs out before the use asked, is renewed inside the use, once: a refresh
token often works only once, so one use per credential renews and the others wait for it and take
what it stored.

Every link is this event loop's. A loop that ends closes what it kept: the reaper task that closes
idle links is cancelled with the loop, and closes the rest then.

.NET runs one host, so a change to a connection closes every link kept for it. Here the API and
the worker are separate processes: a change announces the connection's id on a PostgreSQL channel
when its transaction commits, and a source that keeps links listens on one pinned connection of
its pool while it keeps any, and forgets the connection it hears. The id is all a notice says; a
process that keeps nothing for it does nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import weakref
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp
import asyncpg

from drover.data import TenantWork
from drover.mcp import oauth
from drover.mcp.client import (
    MAX_PAGES,
    Answered,
    ListedTool,
    McpEndpoint,
    McpError,
    McpFailure,
    McpLink,
    SessionGone,
    SignInPrompt,
    ToolListing,
    ToolSignIn,
    _status_failure,
    _transport_failure,
    read_tool,
)
from drover.providers.transport import SecureTransport

_LOG = logging.getLogger(__name__)
_T = TypeVar("_T")
type _Key = tuple[UUID, UUID | None]

CHANGES = "drover_tool_connections"
"""The channel a committed change to a tool connection is announced on, as the connection's id."""
_LISTEN_RETRY = 5.0
_LOOK_EVERY = 0.5
"""How often a listening source looks whether its links or its pool are gone, in seconds."""
_GATE_SWEEP = 1024
"""Gates kept before an unheld one is let go of outside the reaper's sweep."""
_MARGIN = 30.0
"""A token this close to running out is treated as run out, so one use renews it and none races."""
_SIGN_IN_REQUIRED = "This connection needs a sign-in before it can be used."
_NOT_RENEWED = (
    "The tool server's sign-in service could not renew the sign-in just now. The sign-in itself "
    "is unchanged; try again later."
)
_ELSEWHERE = (
    "The tool server names a different sign-in service than the one this connection was set up "
    "with. Nothing was sent to it."
)


class McpToolSource:
    """IToolSource for remote MCP servers. One per event loop in the product (``tool_sessions``)."""

    IDLE_LIMIT = 600.0
    REAP_EVERY = 60.0

    def __init__(self) -> None:
        self._links: dict[_Key, McpLink] = {}
        self._legacy: set[_Key] = set()
        self._gates: dict[UUID, _Gate] = {}
        self._reaper: asyncio.Task[None] | None = None
        self._pool: asyncpg.Pool[asyncpg.Record] | None = None
        self._listener: asyncio.Task[None] | None = None
        self._forgetting: set[asyncio.Task[None]] = set()

    def follow(self, pool: asyncpg.Pool[asyncpg.Record]) -> None:
        """Lets this source hear changes made in other processes, through the pool's database.
        The first pool named is kept; it is asked for a connection only while links are kept."""
        if self._pool is None:
            self._pool = pool

    # region IToolSource

    async def list_tools(self, endpoint: McpEndpoint) -> ToolListing:
        async def work(link: McpLink, use: _Use) -> ToolListing:
            found: list[ListedTool] = []
            time_to_live: float | None = None
            cursor: str | None = None
            for _ in range(MAX_PAGES):
                parameters: dict[str, object] = {} if cursor is None else {"cursor": cursor}
                result = await link.request(
                    "tools/list", parameters, use.authorize, endpoint.max_response_bytes
                )
                raw = result.get("tools")
                if not isinstance(raw, list):
                    raise McpError("The tool server returned an invalid tool list.")
                ttl = result.get("ttlMs")
                if isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl >= 0:
                    time_to_live = ttl / 1000
                for value in raw:
                    tool = read_tool(value)
                    if tool is not None and all(existing.name != tool.name for existing in found):
                        found.append(tool)
                        if len(found) >= endpoint.max_tools:
                            return _listing(link, found, time_to_live)
                next_cursor = result.get("nextCursor")
                if not isinstance(next_cursor, str) or not next_cursor:
                    return _listing(link, found, time_to_live)
                cursor = next_cursor
            raise McpError("The tool server returned too many pages.")

        return await self._use(endpoint, work, may_repeat=True)

    async def call_tool(
        self, endpoint: McpEndpoint, name: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        async def work(link: McpLink, use: _Use) -> dict[str, object]:
            return await link.request(
                "tools/call",
                {"name": name, "arguments": arguments},
                use.authorize,
                endpoint.max_response_bytes,
            )

        return await self._use(endpoint, work, may_repeat=False)

    async def forget(self, connection_id: UUID) -> None:
        """Lets go of whatever is kept for the connection, for every credential."""
        self._legacy = {key for key in self._legacy if key[0] != connection_id}
        for key in [key for key in self._links if key[0] == connection_id]:
            await self._close(key)

    async def aclose(self) -> None:
        reaper, self._reaper = self._reaper, None
        if reaper is not None and not reaper.done():
            reaper.cancel()
        listener, self._listener = self._listener, None
        if listener is not None and not listener.done():
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        for key in list(self._links):
            await self._close(key)

    # endregion

    # region Link lifetime

    async def _use(
        self,
        endpoint: McpEndpoint,
        work: Callable[[McpLink, _Use], Awaitable[_T]],
        *,
        may_repeat: bool,
    ) -> _T:
        """Runs the work on a link for the endpoint within the endpoint's timeout. A kept link the
        server says it forgot is closed; work that only reads is then done once more on a new link.
        A tool call never is: the server may have acted before it answered."""
        key: _Key = (endpoint.connection_id, endpoint.credential_key)
        use = _Use(endpoint, self._gate(endpoint))
        use.gate.users += 1
        try:
            async with asyncio.timeout(endpoint.timeout_seconds):
                return await self._run(key, endpoint, use, work, may_repeat)
        except McpError as failure:
            if failure.ends_session:
                await self._close(key)
            raise
        except TimeoutError as failure:
            raise McpError("The tool server did not answer in time.", McpFailure.TIMED_OUT) from (
                failure
            )
        except Answered as answer:
            refused = _status_failure(answer.status)
            await self._close(key)
            raise refused from None
        except (aiohttp.ClientError, OSError, ValueError) as failure:
            raise _transport_failure(failure) from failure
        finally:
            use.gate.users -= 1

    async def _run(
        self,
        key: _Key,
        endpoint: McpEndpoint,
        use: _Use,
        work: Callable[[McpLink, _Use], Awaitable[_T]],
        may_repeat: bool,
    ) -> _T:
        keeps = endpoint.sign_in is None or endpoint.sign_in.ask_person is None
        kept = self._links.get(key) if keeps else None
        if kept is not None and not kept.fits(endpoint):
            await self._close(key)
            kept = None
        if kept is not None:
            try:
                return await _on(kept, use, work)
            except SessionGone as gone:
                _LOG.info(
                    "The session with tool connection %s cannot be used (%s); repeating: %s",
                    endpoint.connection_id,
                    type(gone).__name__,
                    may_repeat,
                )
                await self._close(key)
                if not may_repeat:
                    raise
        link = McpLink(endpoint)
        try:
            await link.open(use.authorize, endpoint.max_response_bytes, legacy=key in self._legacy)
        except BaseException:
            await link.close(goodbye=False)
            raise
        if link.kind != "stateless":
            self._legacy.add(key)
        if not keeps or key in self._links:
            # A use that may ask a person keeps nothing; another use opened one at the same moment.
            try:
                return await _on(link, use, work)
            finally:
                await link.close()
        self._links[key] = link
        self._start_reaper()
        self._start_listening()
        return await _on(link, use, work)

    async def _close(self, key: _Key) -> None:
        link = self._links.pop(key, None)
        if link is not None:
            await link.close()

    def _start_reaper(self) -> None:
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.get_running_loop().create_task(self._reap())

    async def _reap(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while self._links:
                await asyncio.sleep(self.REAP_EVERY)
                now = time.monotonic()
                for key, link in list(self._links.items()):
                    if link.uses == 0 and now - link.last_used >= self.IDLE_LIMIT:
                        await self._close(key)
                self._sweep_gates()
        except asyncio.CancelledError:
            # The loop is ending: what is kept goes with it, without a goodbye that could wait.
            links, self._links = list(self._links.values()), {}
            for link in links:
                await link.close(goodbye=False)
            if _SOURCES.get(loop) is self:
                del _SOURCES[loop]
            raise

    def _gate(self, endpoint: McpEndpoint) -> _Gate:
        name = endpoint.credential_key or endpoint.connection_id
        gate = self._gates.get(name)
        if gate is None:
            if len(self._gates) >= _GATE_SWEEP:
                self._sweep_gates()
            gate = self._gates[name] = _Gate()
        return gate

    def _sweep_gates(self) -> None:
        """Lets go of the gates nothing needs: no use holds one, it renewed nothing a moment ago,
        and no link is kept for its credential (whose sign-in service it remembers)."""
        kept = {credential or connection for connection, credential in self._links}
        for name, gate in list(self._gates.items()):
            if (
                gate.users == 0
                and not gate.lock.locked()
                and not gate.renewed_within(_MARGIN)
                and name not in kept
            ):
                del self._gates[name]

    # endregion

    # region Changes made elsewhere

    def _start_listening(self) -> None:
        if self._pool is not None and (self._listener is None or self._listener.done()):
            self._listener = asyncio.get_running_loop().create_task(self._listen(self._pool))

    async def _listen(self, pool: asyncpg.Pool[asyncpg.Record]) -> None:
        """Hears changes while links are kept, on one pinned connection, reconnecting after a drop.
        It lets the connection go when no link is left or the pool starts closing, so neither waits
        for it. A pool too small to spare one leaves other processes' changes to the next refusal."""
        if pool.get_max_size() < 4:
            return
        while self._links and not pool.is_closing():
            dropped = asyncio.Event()
            try:
                connection = await pool.acquire()
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as failure:
                _LOG.warning(
                    "Listening for tool connection changes failed: %s", type(failure).__name__
                )
                await asyncio.sleep(_LISTEN_RETRY)
                continue
            try:
                connection.add_termination_listener(lambda _, ended=dropped: ended.set())
                await connection.add_listener(CHANGES, self._heard)
                # A timer in this process while links are kept; nothing is asked of the database.
                while self._links and not pool.is_closing() and not dropped.is_set():
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(_LOOK_EVERY):
                            await dropped.wait()
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as failure:
                _LOG.warning(
                    "Listening for tool connection changes failed: %s", type(failure).__name__
                )
                dropped.set()
            finally:
                await _let_go(pool, connection, self._heard)
            if dropped.is_set() and self._links and not pool.is_closing():
                await asyncio.sleep(_LISTEN_RETRY)

    def _heard(self, connection: object, process: int, channel: str, payload: object) -> None:
        del connection, process, channel
        if not isinstance(payload, str):
            return
        try:
            connection_id = UUID(payload)
        except ValueError:
            return
        if any(key[0] == connection_id for key in self._links):
            task = asyncio.get_running_loop().create_task(self.forget(connection_id))
            self._forgetting.add(task)
            task.add_done_callback(self._forgetting.discard)

    # endregion


async def _let_go(
    pool: asyncpg.Pool[asyncpg.Record],
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    heard: Callable[..., None],
) -> None:
    """Returns the listening connection to its pool; one that cannot stop listening is closed."""
    try:
        if not connection.is_closed():
            await connection.remove_listener(CHANGES, heard)
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
        connection.terminate()
    finally:
        await pool.release(connection)


async def announce_change(work: TenantWork, connection_id: UUID) -> None:
    """Has every process forget what it keeps for the connection once this transaction commits.
    The notice holds the connection's id alone, and nothing happens if the change rolls back."""
    await work.connection.execute("SELECT pg_notify($1,$2)", CHANGES, str(connection_id))


async def _on[T](link: McpLink, use: _Use, work: Callable[[McpLink, _Use], Awaitable[T]]) -> T:
    link.uses += 1
    try:
        return await work(link, use)
    finally:
        link.uses -= 1
        link.last_used = time.monotonic()


def _listing(link: McpLink, tools: list[ListedTool], time_to_live: float | None) -> ToolListing:
    return ToolListing(tools, link.protocol, link.kind == "stateless", time_to_live)


_SOURCES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, McpToolSource] = (
    weakref.WeakKeyDictionary()
)


def tool_sessions() -> McpToolSource:
    """The tool source of the running event loop: every use in this process shares its links."""
    loop = asyncio.get_running_loop()
    found = _SOURCES.get(loop)
    if found is None:
        found = _SOURCES[loop] = McpToolSource()
    return found


async def forget_connection(connection_id: UUID) -> None:
    """Closes what this process keeps for a connection whose credential, protocol setting or
    existence changed, once the change is committed. Other processes hear the change through
    ``announce_change``, made in the change's own transaction."""
    await tool_sessions().forget(connection_id)


# region Sign-in


class _Gate:
    """Lets one use at a time renew a credential's tokens (RefreshGate)."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0
        self.renewed_at: float | None = None
        self.metadata: oauth.OAuthMetadata | None = None

    def renewed_within(self, seconds: float) -> bool:
        return self.renewed_at is not None and time.monotonic() - self.renewed_at < seconds


class _Use:
    """One use of a tool server, as its sign-in sees it (SignInAttempt and KeptTokenCache)."""

    def __init__(self, endpoint: McpEndpoint, gate: _Gate) -> None:
        self.endpoint = endpoint
        self.gate = gate
        self.has_renewed = False
        self.asked = False
        self._tokens: dict[str, Any] | None = None
        self._read = False

    async def authorize(self, exchange: Callable[[str | None], Awaitable[_T]]) -> _T:
        """Runs the exchange with this use's access token, and after a refusal renews it, or has a
        person sign in, and runs it again."""
        for _ in range(3):
            access = await self._access()
            try:
                return await exchange(None if access is None else f"Bearer {access}")
            except Answered as answer:
                if answer.status not in (401, 403):
                    raise
                if self.endpoint.sign_in is None:
                    raise _status_failure(answer.status) from None
                if answer.status == 403 and access is not None:
                    # Signed in, and not allowed this one thing: not a sign-in that ended.
                    raise McpError(
                        "The tool server does not let the signed-in account do this.",
                        McpFailure.UNAUTHORIZED,
                    ) from None
                await self._recover(access, answer.challenge)
        raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)

    def _sign_in_of(self) -> ToolSignIn:
        if self.endpoint.sign_in is None:
            raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)
        return self.endpoint.sign_in

    async def _access(self) -> str | None:
        sign_in = self.endpoint.sign_in
        if sign_in is None:
            return None
        if not self._read:
            self._tokens = _parse(await sign_in.read_tokens())
            self._read = True
        tokens = self._tokens
        if tokens is None:
            return None
        if not self.has_renewed and self._running_out(tokens):
            tokens = await self._renew(str(tokens["access_token"]))
        return str(tokens["access_token"])

    def _running_out(self, tokens: dict[str, Any]) -> bool:
        """Whether the access token ran out, is about to, or runs out before the use wants it
        renewed by. Without a refresh token nothing can be renewed. Tokens renewed a moment ago
        are not renewed again on the strength of a clock."""
        sign_in = self.endpoint.sign_in
        runs_out = _runs_out(tokens)
        if not tokens.get("refresh_token") or runs_out is None or self.gate.renewed_within(_MARGIN):
            return False
        soon = datetime.now(UTC) + timedelta(seconds=_MARGIN)
        wanted = sign_in.renew_before if sign_in is not None else None
        return runs_out <= (wanted if wanted is not None and wanted > soon else soon)

    async def _recover(self, sent: str | None, challenge: str | None) -> None:
        """After a refusal: renew once, or have a person sign in once, or say a sign-in is needed."""
        sign_in = self._sign_in_of()
        if self._tokens is not None and self._tokens.get("refresh_token") and not self.has_renewed:
            await self._renew(sent)
            return
        if sign_in.ask_person is not None and not self.asked:
            await self._sign_in(sign_in, challenge)
            return
        raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)

    async def _renew(self, sent: str | None) -> dict[str, Any]:
        """Renews the tokens once for every use of the credential: the first renews, the others
        wait and take what it stored."""
        sign_in = self._sign_in_of()
        async with self.gate.lock:
            current = _parse(await sign_in.read_tokens())
            if current is None:
                raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)
            if current.get("access_token") != sent:
                # Another use renewed them while this one waited.
                self.has_renewed = True
                self._tokens = current
                return current
            metadata = await self._metadata(None)
            client_id = sign_in.client_id or current.get("client_id")
            if not isinstance(client_id, str) or not client_id:
                raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)
            secret = sign_in.client_secret if sign_in.client_id else current.get("client_secret")
            try:
                renewed = await oauth.refresh_tokens(
                    metadata,
                    client_id=client_id,
                    client_secret=secret if isinstance(secret, str) else None,
                    current=current,
                    allow_private_network=self.endpoint.allow_private_network,
                )
            except oauth.OAuthRefreshError as failure:
                if failure.sign_in_required:
                    raise McpError(
                        _SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True
                    ) from None
                # The service is down or overloaded: the sign-in is as good as it was.
                unanswered = isinstance(
                    failure.__cause__, (aiohttp.ClientConnectionError, OSError, TimeoutError)
                )
                raise McpError(
                    _NOT_RENEWED,
                    McpFailure.UNREACHABLE if unanswered else McpFailure.SERVER_ERROR,
                    ends_session=True,
                ) from None
            for name in ("client_id", "client_secret"):
                if name in current and name not in renewed:
                    renewed[name] = current[name]
            await self._store(renewed)
            return renewed

    async def _store(self, tokens: dict[str, Any]) -> None:
        sign_in = self._sign_in_of()
        await sign_in.write_tokens(json.dumps(tokens, separators=(",", ":")), _runs_out(tokens))
        self.gate.renewed_at = time.monotonic()
        self.has_renewed = True
        self._tokens = tokens

    async def _sign_in(self, sign_in: ToolSignIn, challenge: str | None) -> None:
        """A person signs in: the sign-in service the tool server names (held to the pinned one),
        a client id in the order the protocol asks for, the person's approval, and the exchange."""
        ask = sign_in.ask_person
        if ask is None:
            raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED, ends_session=True)
        self.asked = True
        metadata = await self._metadata(challenge)
        client_id, client_secret, own = await self._client(sign_in, metadata)
        if sign_in.redirect_url is None:
            raise McpError(_SIGN_IN_REQUIRED, McpFailure.SIGN_IN_REQUIRED)
        attempt = oauth.begin_oauth(
            metadata, client_id=client_id, redirect_uri=sign_in.redirect_url
        )
        answer = await ask(SignInPrompt(attempt.authorization_url))
        if answer.state != attempt.state or answer.issuer not in (None, metadata.issuer):
            raise McpError(
                "The sign-in did not come back the way it was sent.", McpFailure.UNAUTHORIZED
            )
        try:
            tokens = await oauth.exchange_code(
                metadata,
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=sign_in.redirect_url,
                code=answer.code,
                verifier=attempt.verifier,
                allow_private_network=self.endpoint.allow_private_network,
            )
        except (ValueError, aiohttp.ClientError, OSError) as failure:
            raise McpError(
                "The sign-in service did not complete the sign-in.", McpFailure.UNAUTHORIZED
            ) from failure
        stored = dict(tokens)
        seconds = stored.get("expires_in")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
            stored["expires_at"] = (
                datetime.now(UTC) + timedelta(seconds=float(min(seconds, 31_536_000)))
            ).isoformat()
        if own:
            stored["client_id"] = client_id
            if client_secret is not None:
                stored["client_secret"] = client_secret
        await self._store(stored)

    async def _client(
        self, sign_in: ToolSignIn, metadata: oauth.OAuthMetadata
    ) -> tuple[str, str | None, bool]:
        """Who this server is to the sign-in service: a client id an admin entered, else the client
        document when the service reads them, else registering itself. The last part says whether
        the id is the source's own, kept with the tokens."""
        if sign_in.client_id:
            return sign_in.client_id, sign_in.client_secret, False
        if sign_in.client_document_url and metadata.client_documents:
            return sign_in.client_document_url, None, True
        if metadata.registration_endpoint is None or sign_in.redirect_url is None:
            raise McpError(
                "The tool server's sign-in service offers no way for this server to name itself.",
                McpFailure.SERVER_ERROR,
            )
        try:
            client = await oauth.register_client(
                metadata,
                redirect_uri=sign_in.redirect_url,
                allow_private_network=self.endpoint.allow_private_network,
                client_name=sign_in.client_name,
            )
        except (ValueError, aiohttp.ClientError, OSError) as failure:
            raise McpError(
                "The tool server's sign-in service did not register this server.",
                McpFailure.SERVER_ERROR,
            ) from failure
        return client.client_id, client.client_secret, True

    async def _metadata(self, challenge: str | None) -> oauth.OAuthMetadata:
        """The sign-in service for this credential: the pinned one, or the one the tool server's
        resource document names. Kept for the credential once found."""
        if self.gate.metadata is not None:
            return self.gate.metadata
        sign_in = self._sign_in_of()
        offered = await self._offered(challenge)
        if sign_in.issuer is not None:
            if offered and not any(_same_service(found, sign_in.issuer) for found in offered):
                raise McpError(_ELSEWHERE, McpFailure.BLOCKED)
            issuer = sign_in.issuer
        elif offered:
            issuer = offered[0]
        else:
            raise McpError(
                "The tool server does not say which sign-in service it uses.",
                McpFailure.SERVER_ERROR,
            )
        if urlsplit(self.endpoint.url).scheme == "https" and urlsplit(issuer).scheme != "https":
            raise McpError(
                "The tool server pointed this server's credentials at an address they must not "
                "go to. Nothing was sent.",
                McpFailure.BLOCKED,
            )
        try:
            metadata = await oauth.discover_oauth(
                issuer, allow_private_network=self.endpoint.allow_private_network
            )
        except (ValueError, TypeError, aiohttp.ClientError, OSError) as failure:
            raise McpError(
                "The tool server's sign-in service could not be used.", McpFailure.SERVER_ERROR
            ) from failure
        self.gate.metadata = metadata
        return metadata

    async def _offered(self, challenge: str | None) -> list[str]:
        """The sign-in services the tool server's resource document names. The document is read on
        the tool server's own origin, at the address its challenge gives or the well-known one."""
        parsed = urlsplit(self.endpoint.url)
        origin = parsed._replace(path="", query="", fragment="").geturl()
        paths = []
        pointed = _resource_metadata(challenge)
        if pointed is not None:
            target = urlsplit(pointed)
            if (target.scheme, target.netloc.lower()) == (parsed.scheme, parsed.netloc.lower()):
                paths.append(target.path + (f"?{target.query}" if target.query else ""))
        suffix = parsed.path.rstrip("/")
        if suffix:
            paths.append(f"/.well-known/oauth-protected-resource{suffix}")
        paths.append("/.well-known/oauth-protected-resource")
        async with SecureTransport(
            origin,
            allow_private_network=self.endpoint.allow_private_network,
            max_json_bytes=256 * 1024,
            timeout_seconds=20,
        ) as transport:
            for path in dict.fromkeys(paths):
                try:
                    response = await transport.request_json("GET", path)
                except (aiohttp.ClientError, OSError, ValueError):
                    continue
                if response.status != 200 or not isinstance(response.body, dict):
                    continue
                servers = response.body.get("authorization_servers")
                if isinstance(servers, list):
                    return [found for found in servers if isinstance(found, str) and found][:8]
        return []


def _parse(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    access = value.get("access_token")
    if not isinstance(access, str) or not access or "\r" in access or "\n" in access:
        return None
    return value


def _runs_out(tokens: dict[str, Any]) -> datetime | None:
    value = tokens.get("expires_at")
    if not isinstance(value, str):
        return None
    try:
        found = datetime.fromisoformat(value)
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def _same_service(one: str, other: str) -> bool:
    first, second = urlsplit(one), urlsplit(other)
    return (
        first.scheme == second.scheme
        and first.port == second.port
        and (first.hostname or "").lower() == (second.hostname or "").lower()
        and first.path.rstrip("/") == second.path.rstrip("/")
    )


def _resource_metadata(challenge: str | None) -> str | None:
    if not challenge:
        return None
    marker = 'resource_metadata="'
    start = challenge.find(marker)
    if start < 0:
        return None
    end = challenge.find('"', start + len(marker))
    return challenge[start + len(marker) : end] if end > start else None


# endregion
