"""Authenticated, DNS-pinned egress proxy for isolated sandboxes."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections import OrderedDict
from uuid import UUID

import asyncpg

from drover.data import TenantScopeError
from drover.egress.directory import EgressDirectory
from drover.egress.head import MAX_HEAD_BYTES, ProxyRequestHead
from drover.egress.policy import EgressGrant, destination_refusal
from drover.egress.settings import BrokerSettings
from drover.egress.usage import EgressUsage
from drover.policy import Policy
from drover.providers.transport import is_refused_address

_HEAD_END = b"\r\n\r\n"
_MEGABYTE = 1024 * 1024
_MAX_FAILURE_PEERS = 4096
_LOG = logging.getLogger(__name__)


class EgressProxy:
    """Serve one-request HTTP proxy connections and opaque CONNECT tunnels.

    CONNECT hides the tunneled protocol and requests from the broker. It can enforce only the authenticated sandbox,
    checked destination, current network grant, idle lifetime, and aggregate byte budget. Plain HTTP is stricter:
    exactly one validated request and its declared body are forwarded.
    """

    def __init__(
        self,
        directory: EgressDirectory,
        settings: BrokerSettings,
        policy: Policy,
        usage: EgressUsage | None = None,
    ) -> None:
        self._directory = directory
        self._settings = settings
        self._policy = policy
        self._usage = usage or EgressUsage()
        self._failures: OrderedDict[str, tuple[int, int]] = OrderedDict()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer_value = writer.get_extra_info("peername")
        peer = str(peer_value[0]) if isinstance(peer_value, tuple) and peer_value else "-"
        sandbox: UUID | None = None
        host = "-"
        port = 0
        outcome = "error"
        uploaded = downloaded = 0
        slot = False
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            if self._blocked(peer):
                outcome = "address_blocked"
                await self._refuse(writer, 429, "Too many failed sign-ins from this address.")
                return
            head = await asyncio.wait_for(_read_head(reader), timeout=self._settings.idle_seconds)
            if head is None:
                outcome = "bad_request"
                await self._refuse(writer, 400, "This proxy did not understand the request.")
                return
            credentials = head.credentials()
            if credentials is None:
                outcome = "sign_in_asked"
                await self._refuse(
                    writer,
                    407,
                    "Proxy sign-in required.",
                    'Proxy-Authenticate: Basic realm="drover"',
                )
                return
            grant = await asyncio.wait_for(
                self._directory.find(credentials[0], credentials[1]),
                timeout=self._settings.connect_seconds,
            )
            if grant is None:
                self._failed(peer)
                outcome = "unauthorized"
                await self._refuse(
                    writer,
                    407,
                    "Proxy sign-in required.",
                    'Proxy-Authenticate: Basic realm="drover"',
                )
                return
            sandbox = grant.sandbox_id
            destination = head.destination()
            if destination is None:
                outcome = "bad_request"
                await self._refuse(writer, 400, "This proxy received a malformed destination.")
                return
            host, port = destination
            refusal = destination_refusal(grant.network, host, port, self._settings.allowed_ports)
            if refusal is not None:
                outcome, sentence = refusal
                await self._refuse(writer, 403, sentence)
                return
            try:
                body_length = 0 if head.method.upper() == "CONNECT" else head.body_length()
            except ValueError:
                outcome = "bad_request"
                await self._refuse(writer, 400, "This proxy received ambiguous request framing.")
                return
            connections = _limit(self._policy, "MaxBrokerConnectionsPerSandbox")
            if not self._usage.try_open(sandbox, connections):
                outcome = "limit"
                await self._refuse(
                    writer, 429, "This sandbox has too many connections open.", "Retry-After: 5"
                )
                return
            slot = True
            byte_limit = _limit(self._policy, "MaxBrokerMegabytesPerSandboxPerHour") * _MEGABYTE
            used = self._usage.bytes_in_last_hour(sandbox)
            if used >= byte_limit or body_length >= byte_limit - used:
                outcome = "limit"
                await self._refuse(
                    writer,
                    429,
                    "This sandbox has reached its hourly data limit.",
                    "Retry-After: 60",
                )
                return
            upstream_reader, upstream_writer, failure = await self._connect(host, port)
            if upstream_reader is None or upstream_writer is None:
                outcome = failure
                status = 403 if failure == "blocked_address" else 502
                await self._refuse(
                    writer, status, "The requested host could not be reached safely."
                )
                return
            if not await self._still_allowed(grant, credentials[1], host, port):
                outcome = "revoked"
                return
            if head.method.upper() == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await self._drain(writer)
                uploaded, downloaded, outcome = await self._relay_tunnel(
                    reader,
                    writer,
                    upstream_reader,
                    upstream_writer,
                    grant,
                    credentials[1],
                    host,
                    port,
                    byte_limit,
                )
            else:
                upstream_writer.write(head.forwarded_head(host, port))
                await self._drain(upstream_writer)
                uploaded, sent, upload_outcome = await self._send_checked_body(
                    reader,
                    upstream_writer,
                    grant,
                    credentials[1],
                    host,
                    port,
                    body_length,
                    byte_limit,
                )
                if not sent:
                    outcome = upload_outcome
                    return
                downloaded, outcome = await self._relay_response(
                    writer,
                    upstream_reader,
                    grant,
                    credentials[1],
                    host,
                    port,
                    byte_limit,
                )
        except (TimeoutError, asyncio.IncompleteReadError):
            outcome = "idle"
        except (ConnectionError, OSError):
            outcome = "closed"
        finally:
            if slot and sandbox is not None:
                self._usage.close(sandbox)
            if upstream_writer is not None:
                await self._close(upstream_writer)
            await self._close(writer)
            _LOG.info(
                "egress outcome=%s sandbox=%s host=%s port=%d up=%d down=%d",
                outcome,
                sandbox or "-",
                host,
                port,
                uploaded,
                downloaded,
            )

    async def _connect(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader | None, asyncio.StreamWriter | None, str]:
        try:
            found = await asyncio.wait_for(
                asyncio.get_running_loop().getaddrinfo(
                    host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
                ),
                timeout=self._settings.connect_seconds,
            )
        except (OSError, TimeoutError):
            return None, None, "unresolved"
        addresses = tuple(dict.fromkeys(item[4][0] for item in found))
        if not addresses:
            return None, None, "unresolved"
        if any(is_refused_address(address) for address in addresses):
            return None, None, "blocked_address"
        for address in addresses:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(address, port),
                    timeout=self._settings.connect_seconds,
                )
                return reader, writer, ""
            except (OSError, TimeoutError):
                continue
        return None, None, "unreachable"

    async def _send_body(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        sandbox: UUID,
        length: int,
        limit: int,
    ) -> tuple[int, bool]:
        sent = 0
        while sent < length:
            data = await asyncio.wait_for(
                reader.readexactly(min(16 * 1024, length - sent)),
                timeout=self._settings.idle_seconds,
            )
            if not self._charge(sandbox, len(data), limit):
                return sent + len(data), False
            sent += len(data)
            writer.write(data)
            await self._drain(writer)
        return sent, True

    async def _send_checked_body(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        grant: EgressGrant,
        token: str,
        host: str,
        port: int,
        length: int,
        limit: int,
    ) -> tuple[int, bool, str]:
        upload = asyncio.create_task(
            self._send_body(reader, writer, grant.sandbox_id, length, limit)
        )
        monitor = asyncio.create_task(self._monitor(grant, token, host, port))
        try:
            done, _ = await asyncio.wait((upload, monitor), return_when=asyncio.FIRST_COMPLETED)
            if monitor in done:
                return 0, False, monitor.result()
            sent, complete = upload.result()
            return sent, complete, "ok" if complete else "limit"
        finally:
            upload.cancel()
            monitor.cancel()
            await asyncio.gather(upload, monitor, return_exceptions=True)

    async def _relay_tunnel(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
        grant: EgressGrant,
        token: str,
        host: str,
        port: int,
        limit: int,
    ) -> tuple[int, int, str]:
        counts = [0, 0]
        upload = asyncio.create_task(
            self._copy(client_reader, upstream_writer, grant.sandbox_id, limit, counts, 0)
        )
        download = asyncio.create_task(
            self._copy(upstream_reader, client_writer, grant.sandbox_id, limit, counts, 1)
        )
        monitor = asyncio.create_task(self._monitor(grant, token, host, port))
        tasks = {upload, download, monitor}
        try:
            while tasks:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                if monitor in done:
                    return counts[0], counts[1], monitor.result()
                if download in done:
                    result = download.result()
                    return counts[0], counts[1], "ok" if result == "eof" else result
                if upload in done:
                    result = upload.result()
                    if result != "eof":
                        return counts[0], counts[1], result
                    tasks.remove(upload)
                    if upstream_writer.can_write_eof():
                        upstream_writer.write_eof()
                        await self._drain(upstream_writer)
            raise RuntimeError("The egress relay ended without an outcome.")
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _relay_response(
        self,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        grant: EgressGrant,
        token: str,
        host: str,
        port: int,
        limit: int,
    ) -> tuple[int, str]:
        counts = [0, 0]
        download = asyncio.create_task(
            self._copy(upstream_reader, client_writer, grant.sandbox_id, limit, counts, 1)
        )
        monitor = asyncio.create_task(self._monitor(grant, token, host, port))
        try:
            done, _ = await asyncio.wait((download, monitor), return_when=asyncio.FIRST_COMPLETED)
            if monitor in done:
                return counts[1], monitor.result()
            result = download.result()
            return counts[1], "ok" if result == "eof" else result
        finally:
            download.cancel()
            monitor.cancel()
            await asyncio.gather(download, monitor, return_exceptions=True)

    async def _copy(
        self,
        source: asyncio.StreamReader,
        target: asyncio.StreamWriter,
        sandbox: UUID,
        limit: int,
        counts: list[int],
        index: int,
    ) -> str:
        try:
            while True:
                moved = sum(counts)
                try:
                    data = await asyncio.wait_for(
                        source.read(16 * 1024), timeout=self._settings.idle_seconds
                    )
                except TimeoutError:
                    # A tunnel is idle only when the other direction was quiet as well.
                    if sum(counts) != moved:
                        continue
                    return "idle"
                if not data:
                    return "eof"
                counts[index] += len(data)
                if not self._charge(sandbox, len(data), limit):
                    return "limit"
                target.write(data)
                await self._drain(target)
        except TimeoutError:
            return "idle"
        except (ConnectionError, OSError):
            return "closed"

    async def _monitor(self, grant: EgressGrant, token: str, host: str, port: int) -> str:
        while True:
            await asyncio.sleep(self._settings.revalidate_seconds)
            if not await self._still_allowed(grant, token, host, port):
                return "revoked"

    async def _still_allowed(self, grant: EgressGrant, token: str, host: str, port: int) -> bool:
        try:
            current = await asyncio.wait_for(
                self._directory.find(grant.sandbox_id, token),
                timeout=self._settings.connect_seconds,
            )
        except (asyncpg.PostgresError, OSError, TenantScopeError, TimeoutError, ValueError):
            return False
        return (
            current is not None
            and destination_refusal(current.network, host, port, self._settings.allowed_ports)
            is None
        )

    def _charge(self, sandbox: UUID, count: int, limit: int) -> bool:
        self._usage.add_bytes(sandbox, count)
        return self._usage.bytes_in_last_hour(sandbox) < limit

    async def _drain(self, writer: asyncio.StreamWriter) -> None:
        await asyncio.wait_for(writer.drain(), timeout=self._settings.idle_seconds)

    async def _close(self, writer: asyncio.StreamWriter) -> None:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=self._settings.idle_seconds)
        except (ConnectionError, OSError, TimeoutError):
            return

    async def _refuse(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        sentence: str,
        extra: str | None = None,
    ) -> None:
        reasons = {
            400: "Bad Request",
            403: "Forbidden",
            407: "Proxy Authentication Required",
            429: "Too Many Requests",
        }
        body = f"{sentence}\n".encode()
        optional = "" if extra is None else f"{extra}\r\n"
        writer.write(
            (
                f"HTTP/1.1 {status} {reasons.get(status, 'Bad Gateway')}\r\n{optional}"
                f"Content-Type: text/plain; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            + body
        )
        await self._drain(writer)

    def _blocked(self, peer: str) -> bool:
        minute = int(time.time()) // 60
        self._prune_failures(minute)
        known = self._failures.get(peer)
        return bool(
            known and known[0] == minute and known[1] >= self._settings.sign_in_failures_per_minute
        )

    def _failed(self, peer: str) -> None:
        minute = int(time.time()) // 60
        self._prune_failures(minute)
        known = self._failures.pop(peer, None)
        self._failures[peer] = (minute, known[1] + 1 if known else 1)
        while len(self._failures) > _MAX_FAILURE_PEERS:
            self._failures.popitem(last=False)

    def _prune_failures(self, minute: int) -> None:
        stale = [peer for peer, known in self._failures.items() if known[0] != minute]
        for peer in stale:
            self._failures.pop(peer, None)


async def _read_head(reader: asyncio.StreamReader) -> ProxyRequestHead | None:
    try:
        raw = await reader.readuntil(_HEAD_END)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None
    if len(raw) - len(_HEAD_END) > MAX_HEAD_BYTES:
        return None
    return ProxyRequestHead.parse(raw[: -len(_HEAD_END)])


def _limit(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)
