"""Authenticated, DNS-pinned egress proxy for isolated sandboxes."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from uuid import UUID

from drover.egress.directory import EgressDirectory
from drover.egress.head import MAX_HEAD_BYTES, ProxyRequestHead
from drover.egress.policy import destination_refusal
from drover.egress.settings import BrokerSettings
from drover.egress.usage import EgressUsage
from drover.policy import Policy

_HEAD_END = b"\r\n\r\n"
_MEGABYTE = 1024 * 1024
_LOG = logging.getLogger(__name__)


class EgressProxy:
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
        self._failures: dict[str, tuple[int, int]] = {}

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
                await _refuse(writer, 429, "Too many failed sign-ins from this address.")
                return
            head, leftover = await asyncio.wait_for(
                _read_head(reader), timeout=self._settings.idle_seconds
            )
            if head is None:
                outcome = "bad_request"
                await _refuse(writer, 400, "This proxy did not understand the request.")
                return
            credentials = head.credentials()
            grant = (
                await self._directory.find(credentials[0], credentials[1])
                if credentials is not None
                else None
            )
            if grant is None:
                if credentials is not None:
                    self._failed(peer)
                outcome = "sign_in_asked" if credentials is None else "unauthorized"
                await _refuse(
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
                await _refuse(writer, 400, "This proxy forwards CONNECT and http:// requests only.")
                return
            host, port = destination
            refusal = destination_refusal(grant.network, host, port, self._settings.allowed_ports)
            if refusal is not None:
                outcome, sentence = refusal
                await _refuse(writer, 403, sentence)
                return
            connections = _limit(self._policy, "MaxBrokerConnectionsPerSandbox")
            if not self._usage.try_open(sandbox, connections):
                outcome = "limit"
                await _refuse(
                    writer, 429, "This sandbox has too many connections open.", "Retry-After: 5"
                )
                return
            slot = True
            byte_limit = _limit(self._policy, "MaxBrokerMegabytesPerSandboxPerHour") * _MEGABYTE
            if self._usage.bytes_in_last_hour(sandbox) >= byte_limit:
                outcome = "limit"
                await _refuse(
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
                await _refuse(writer, status, "The requested host could not be reached safely.")
                return
            if head.method.upper() == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                upstream_writer.write(head.forwarded_head())
            if leftover:
                upstream_writer.write(leftover)
            await upstream_writer.drain()
            uploaded, downloaded, outcome = await self._relay(
                reader, writer, upstream_reader, upstream_writer, sandbox, byte_limit
            )
        except (TimeoutError, asyncio.IncompleteReadError):
            outcome = "idle"
        except (ConnectionError, OSError):
            outcome = "closed"
        finally:
            if slot and sandbox is not None:
                self._usage.close(sandbox)
            if upstream_writer is not None:
                upstream_writer.close()
                await upstream_writer.wait_closed()
            writer.close()
            await writer.wait_closed()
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
        if any(_refused(address) for address in addresses):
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

    async def _relay(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
        sandbox: UUID,
        limit: int,
    ) -> tuple[int, int, str]:
        counts = [0, 0]
        limited = False

        async def copy(
            source: asyncio.StreamReader, target: asyncio.StreamWriter, index: int
        ) -> None:
            nonlocal limited
            while True:
                data = await asyncio.wait_for(
                    source.read(16 * 1024), timeout=self._settings.idle_seconds
                )
                if not data:
                    return
                self._usage.add_bytes(sandbox, len(data))
                counts[index] += len(data)
                if self._usage.bytes_in_last_hour(sandbox) >= limit:
                    limited = True
                    return
                target.write(data)
                await target.drain()

        tasks = (
            asyncio.create_task(copy(client_reader, upstream_writer, 0)),
            asyncio.create_task(copy(upstream_reader, client_writer, 1)),
        )
        try:
            await asyncio.gather(*tasks)
            return counts[0], counts[1], "limit" if limited else "ok"
        except TimeoutError:
            return counts[0], counts[1], "idle"
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def _blocked(self, peer: str) -> bool:
        minute = int(time.time()) // 60
        known = self._failures.get(peer)
        return bool(
            known and known[0] == minute and known[1] >= self._settings.sign_in_failures_per_minute
        )

    def _failed(self, peer: str) -> None:
        minute = int(time.time()) // 60
        if len(self._failures) > 4096:
            self._failures.clear()
        known = self._failures.get(peer)
        self._failures[peer] = (minute, known[1] + 1 if known and known[0] == minute else 1)


async def _read_head(
    reader: asyncio.StreamReader,
) -> tuple[ProxyRequestHead | None, bytes]:
    try:
        raw = await reader.readuntil(_HEAD_END)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None, b""
    if len(raw) - len(_HEAD_END) > MAX_HEAD_BYTES:
        return None, b""
    return ProxyRequestHead.parse(raw[: -len(_HEAD_END)]), b""


async def _refuse(
    writer: asyncio.StreamWriter, status: int, sentence: str, extra: str | None = None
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
    await writer.drain()


def _refused(value: str) -> bool:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return True
    return not address.is_global


def _limit(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)
