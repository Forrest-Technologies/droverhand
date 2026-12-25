"""A provider's fixed https address answered by a local recorded server, for adapters whose address
is not configurable (a hosted API such as api.bland.ai or api.openai.com).

A certificate is made here for the provider's host names; the server presents it and the adapter's
connector trusts it and nothing else. The name resolves to the loopback address and the server's
port. Only the connector is swapped, the way .NET's rigs swap the message handler: the adapter
still builds its own request for its own address.
"""

from __future__ import annotations

import datetime
import socket
import ssl
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import aiohttp
import pytest
from aiohttp.abc import AbstractResolver, ResolveResult
from conformance_http import Exchange, RecordedServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from yarl import URL


@cache
def certificate(hosts: tuple[str, ...]) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """The server's context for ``hosts``, and a client's context that trusts it alone."""
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in hosts]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA384())
    )
    pem = made.public_bytes(serialization.Encoding.PEM)
    with tempfile.TemporaryDirectory() as folder:
        chain = Path(folder) / "chain.pem"
        chain.write_bytes(
            pem
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        server.load_cert_chain(chain)
    return server, ssl.create_default_context(cadata=pem.decode())


class _Loopback(AbstractResolver):
    """Answers the provider's host names with the loopback address and the server's port."""

    def __init__(self, hosts: tuple[str, ...], port: int) -> None:
        self._hosts = hosts
        self._port = port

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        assert host in self._hosts, host
        return [
            ResolveResult(
                hostname=host,
                host="127.0.0.1",
                port=self._port,
                family=socket.AF_INET,
                proto=socket.IPPROTO_TCP,
                flags=0,
            )
        ]

    async def close(self) -> None:
        return None


def connector_settings(options: dict[str, Any]) -> dict[str, Any]:
    """What ``guarded_connector`` was asked for, as a stand-in's ``aiohttp.TCPConnector`` takes
    it. ``reuse`` is the guarded connector's own word, passed on as the real one passes it."""
    settings = dict(options)
    settings.pop("ttl_dns_cache", None)
    if not settings.pop("reuse", True):
        settings.update(keepalive_timeout=None, force_close=True)
    return settings


@contextmanager
def answered_by(
    hosts: tuple[str, ...], port: int, adapter: ModuleType, client: ssl.SSLContext
) -> Iterator[None]:
    """While the block runs, a connector ``adapter`` (the module that names
    ``guarded_connector``) builds reaches ``hosts`` at the loopback address and ``port`` and trusts
    ``client``'s certificate alone. A connector is bound when it is built, so two rigs can run
    side by side."""

    def connector(_: bool, **options: Any) -> aiohttp.TCPConnector:
        return aiohttp.TCPConnector(
            resolver=_Loopback(hosts, port), ssl=client, **connector_settings(options)
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(adapter, "guarded_connector", connector)
        yield


@asynccontextmanager
async def recorded_at(
    hosts: tuple[str, ...], exchanges: list[Exchange], adapter: ModuleType
) -> AsyncIterator[RecordedServer]:
    """A recorded server answering for ``hosts`` over https while the block runs."""
    server_context, client_context = certificate(hosts)
    server = RecordedServer(exchanges, ssl=server_context)
    port = URL(await server.start()).port or 0
    try:
        with answered_by(hosts, port, adapter, client_context):
            yield server
    finally:
        await server.close()
