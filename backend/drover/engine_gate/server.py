"""One-request Docker proxy gate with an allowlisted exec byte stream."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from enum import Enum

from drover.engine_gate import bodies
from drover.engine_gate.protocol import GateHead
from drover.engine_gate.settings import GateSettings

OpenUpstream = Callable[[], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]

REFUSAL_SENTENCE = (
    "The docker gate refused this request. It only allows the calls the sandbox "
    "adapter makes, with the settings it uses."
)
# The engine routes on the decoded, cleaned path: `/containers/%63reate`, `/v1/containers/create`
# and `/containers/./create` all reach the create handler. The gate does not try to decode the
# way the engine does. It accepts only a path that is already in the one plain spelling the
# adapter sends, so the text it checks is the text the engine routes.
_PLAIN_PATH = re.compile(r"^(?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$", re.ASCII)
_VERSION = re.compile(r"^/v[0-9.]+(?=/)", re.ASCII)
_NAME = re.compile(r"^name=(drover-[0-9a-f]{32})$", re.ASCII)
_CONTAINER_EXEC = re.compile(r"^/containers/drover-[0-9a-f]{32}/exec$", re.ASCII)
_EXEC_START = re.compile(r"^/exec/[0-9a-f]{64}/start$", re.ASCII)
_EXEC_RESIZE = re.compile(r"^/exec/[0-9a-f]{64}/resize$", re.ASCII)
_RESIZE_QUERY = re.compile(r"^h=([1-9][0-9]{0,2})&w=([1-9][0-9]{0,2})$", re.ASCII)
_NETWORK_ACTION = re.compile(r"^/networks/drover-net-[0-9a-f]{32}/(connect|disconnect)$", re.ASCII)
_RENAME = re.compile(r"^/containers/drover-[0-9a-f]{32}/rename$", re.ASCII)
# Every call without a body rule that the sandbox adapter makes. Anything else is refused here,
# whatever stands behind the gate.
_FORWARDED = {
    "GET": re.compile(
        r"^/(?:_ping|version|containers/json|containers/drover-[0-9a-f]{32}/json"
        r"|volumes/drover-[0-9a-f]{32}|networks|networks/drover-net-[0-9a-f]{32}"
        r"|exec/[0-9a-f]{64}/json)$",
        re.ASCII,
    ),
    "POST": re.compile(r"^/containers/drover-[0-9a-f]{32}/(?:start|stop)$", re.ASCII),
    "DELETE": re.compile(
        r"^/(?:(?:containers|volumes)/drover-[0-9a-f]{32}|networks/drover-net-[0-9a-f]{32})$",
        re.ASCII,
    ),
}


class Route(Enum):
    REFUSED = "refused"
    FORWARD = "forward"
    RENAME = "rename"
    CONTAINER_CREATE = "container_create"
    EXEC_CREATE = "exec_create"
    EXEC_START = "exec_start"
    EXEC_RESIZE = "exec_resize"
    VOLUME_CREATE = "volume_create"
    NETWORK_CREATE = "network_create"
    NETWORK_CONNECT = "network_connect"
    NETWORK_DISCONNECT = "network_disconnect"


class GateServer:
    """Validate one client request, then relay one upstream response."""

    read_limit = 30.0
    idle_limit = 5 * 60.0
    finish_limit = 2.0
    max_exec_start_body = 4096

    def __init__(
        self,
        settings: GateSettings,
        open_upstream: OpenUpstream,
        logger: logging.Logger | None = None,
    ) -> None:
        self._settings = settings
        self._open_upstream = open_upstream
        self._logger = logger or logging.getLogger(__name__)

    async def serve(
        self,
        client: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        peer: str,
    ) -> None:
        route = "unread"
        try:
            async with asyncio.timeout(self.read_limit):
                try:
                    head_bytes, leftover = await _read_head(client)
                except (ValueError, asyncio.IncompleteReadError):
                    await _refuse(client_writer)
                    self._logger.warning("Gate refused %s head from %s", route, peer)
                    return
                head = GateHead.parse(head_bytes)
                if head is None:
                    await _refuse(client_writer)
                    self._logger.warning("Gate refused %s head from %s", route, peer)
                    return

                kind, name = _classify(head)
                route = kind.value
                if (
                    head.has_transfer_encoding
                    or head.content_length > GateSettings.max_body_bytes
                    or (kind is not Route.EXEC_START and head.header("Upgrade") is not None)
                ):
                    await _refuse(client_writer)
                    self._logger.warning("Gate refused %s framing from %s", route, peer)
                    return

                body, extra = await _read_body(client, leftover, head.content_length)
            reason = self._check(kind, head, name, body)
            if reason is not None:
                await _refuse(client_writer)
                self._logger.warning("Gate refused %s %s from %s", route, reason, peer)
                return

            upstream, upstream_writer = await self._open_upstream()
            try:
                upgrade = kind is Route.EXEC_START
                upstream_writer.write(head.forwarded(upgrade) + body)
                await upstream_writer.drain()
                if upgrade:
                    await _relay_upgrade(
                        client,
                        client_writer,
                        upstream,
                        upstream_writer,
                        extra,
                    )
                else:
                    await _copy(upstream, client_writer, self.idle_limit)
            finally:
                upstream_writer.close()
                await upstream_writer.wait_closed()
        except (OSError, asyncio.IncompleteReadError, TimeoutError, ValueError) as failure:
            self._logger.info(
                "Gate connection from %s ended on %s: %s",
                peer,
                route,
                type(failure).__name__,
            )

    @classmethod
    async def finish(cls, client: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Half-close output, then drain unread client input for at most two seconds."""

        try:
            if writer.can_write_eof():
                writer.write_eof()
                await writer.drain()
            async with asyncio.timeout(cls.finish_limit):
                while await client.read(4096):
                    pass
        except (OSError, RuntimeError, TimeoutError):
            return

    def _check(self, kind: Route, head: GateHead, name: str, body: bytes) -> str | None:
        if kind is Route.REFUSED:
            return "route"
        if kind is Route.RENAME:
            return None if _NAME.fullmatch(head.query) and not body else "name"
        if kind is Route.CONTAINER_CREATE:
            if head.query != f"name={name}" or not bodies.is_container_name(name):
                return "name"
            return bodies.container_create(body, name, self._settings)
        if kind is Route.EXEC_CREATE:
            return "query" if head.query else bodies.exec_create(body, self._settings)
        if kind is Route.VOLUME_CREATE:
            return "query" if head.query else bodies.volume_create(body)
        if kind is Route.NETWORK_CREATE:
            return "query" if head.query else bodies.network_create(body)
        if kind is Route.NETWORK_CONNECT:
            return "query" if head.query else bodies.network_connect(body, self._settings)
        if kind is Route.NETWORK_DISCONNECT:
            return "query" if head.query else bodies.network_disconnect(body)
        if kind is Route.EXEC_RESIZE:
            match = _RESIZE_QUERY.fullmatch(head.query)
            if match is None or body:
                return "exec_resize"
            rows, columns = int(match.group(1)), int(match.group(2))
            if not 5 <= rows <= 200 or not 20 <= columns <= 500:
                return "exec_resize"
            return None
        if kind is Route.EXEC_START:
            connection = head.header("Connection")
            allowed = (
                (head.header("Upgrade") or "").casefold() == "tcp"
                and connection is not None
                and "upgrade" in connection.casefold()
                and head.content_length <= self.max_exec_start_body
                and not head.query
            )
            return None if allowed else "exec_start"
        return None


def _classify(head: GateHead) -> tuple[Route, str]:
    if "%" in head.path or _PLAIN_PATH.fullmatch(head.path) is None:
        return Route.REFUSED, ""
    if any(segment in {".", ".."} for segment in head.path.split("/")):
        return Route.REFUSED, ""
    path = _VERSION.sub("", head.path)
    if head.method != "POST":
        allowed = _FORWARDED.get(head.method)
        known = allowed is not None and allowed.fullmatch(path) is not None
        return (Route.FORWARD if known else Route.REFUSED), ""
    if path == "/containers/create":
        match = _NAME.fullmatch(head.query)
        return Route.CONTAINER_CREATE, match.group(1) if match else ""
    if _CONTAINER_EXEC.fullmatch(path):
        return Route.EXEC_CREATE, ""
    if path == "/volumes/create":
        return Route.VOLUME_CREATE, ""
    if path == "/networks/create":
        return Route.NETWORK_CREATE, ""
    if _EXEC_START.fullmatch(path):
        return Route.EXEC_START, ""
    if _EXEC_RESIZE.fullmatch(path):
        return Route.EXEC_RESIZE, ""
    action = _NETWORK_ACTION.fullmatch(path)
    if action:
        route = Route.NETWORK_CONNECT if action.group(1) == "connect" else Route.NETWORK_DISCONNECT
        return route, ""
    if _RENAME.fullmatch(path):
        return Route.RENAME, ""
    if _FORWARDED["POST"].fullmatch(path):
        return Route.FORWARD, ""
    return Route.REFUSED, ""


async def _read_head(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    seen = bytearray()
    while len(seen) < GateHead.max_bytes + 2048:
        part = await reader.read(2048)
        if not part:
            raise asyncio.IncompleteReadError(bytes(seen), None)
        seen.extend(part)
        end = seen.find(b"\r\n\r\n")
        if end >= 0:
            split = end + 4
            if split > GateHead.max_bytes:
                raise ValueError("head")
            return bytes(seen[:split]), bytes(seen[split:])
    raise ValueError("head")


async def _read_body(
    reader: asyncio.StreamReader, leftover: bytes, length: int
) -> tuple[bytes, bytes]:
    have = min(length, len(leftover))
    body = leftover[:have]
    if have < length:
        body += await reader.readexactly(length - have)
    return body, leftover[have:]


async def _copy(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, idle_limit: float
) -> None:
    while True:
        part = await asyncio.wait_for(reader.read(16 * 1024), timeout=idle_limit)
        if not part:
            return
        writer.write(part)
        await writer.drain()


async def _relay_upgrade(
    client: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
    extra: bytes,
) -> None:
    answer, after_head = await _read_head(upstream)
    client_writer.write(answer)
    if not answer.decode("latin-1").startswith("HTTP/1.1 101"):
        client_writer.write(after_head)
        await client_writer.drain()
        await _copy(upstream, client_writer, GateServer.idle_limit)
        return
    client_writer.write(after_head)
    upstream_writer.write(extra)
    await client_writer.drain()
    await upstream_writer.drain()
    await asyncio.gather(
        _pipe(client, upstream_writer),
        _pipe(upstream, client_writer),
    )


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while True:
        part = await reader.read(16 * 1024)
        if not part:
            if writer.can_write_eof():
                writer.write_eof()
                await writer.drain()
            return
        writer.write(part)
        await writer.drain()


async def _refuse(writer: asyncio.StreamWriter) -> None:
    body = REFUSAL_SENTENCE.encode()
    head = (
        "HTTP/1.1 403 Forbidden\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(head + body)
    await writer.drain()
