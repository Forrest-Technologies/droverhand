"""Lifecycle owner for the sandbox credential-broker listener."""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import Sequence
from uuid import UUID

from drover.data import DatabasePool
from drover.egress.directory import EgressDirectory
from drover.egress.head import MAX_HEAD_BYTES
from drover.egress.proxy import EgressProxy
from drover.egress.settings import BrokerSettings
from drover.egress.tokens import EgressTokens
from drover.policy import Policy


class EgressBroker:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        keys: Sequence[bytes],
        settings: BrokerSettings | None = None,
    ) -> None:
        self.settings = settings or BrokerSettings()
        self.tokens = EgressTokens(keys)
        directory = EgressDirectory(pool, self.tokens, policy)
        self._proxy = EgressProxy(directory, self.settings, policy)
        self._server: asyncio.Server | None = None
        self._active: set[asyncio.Task[None]] = set()

    def issue(self, sandbox_id: UUID) -> str:
        return self.tokens.issue(sandbox_id)

    def verify(self, sandbox_id: UUID, token: str) -> bool:
        return self.tokens.verify(sandbox_id, token)

    @property
    def port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.settings.port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._serve,
            self.settings.host,
            self.settings.port,
            ssl=_tls(self.settings),
            limit=MAX_HEAD_BYTES + 4096,
        )

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            await server.wait_closed()
        active = tuple(self._active)
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._active.add(task)
        try:
            await self._proxy.serve(reader, writer)
        finally:
            if task is not None:
                self._active.discard(task)


def _tls(settings: BrokerSettings) -> ssl.SSLContext | None:
    if settings.certificate_path is None:
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(settings.certificate_path, settings.certificate_key_path)
    return context
