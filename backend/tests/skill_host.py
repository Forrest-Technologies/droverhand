"""A local HTTPS server that answers for every host name, for the tests that import a skill."""

import datetime
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from drover.providers import transport
from drover.skills import fetch


def _certificate(folder: Path, names: list[str]) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """The server's own certificate for these names, and a client that trusts only it."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "skill host")])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    public = made.public_bytes(serialization.Encoding.PEM)
    folder.mkdir(exist_ok=True)
    path = folder / "host.pem"
    path.write_bytes(
        public
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(path)
    return server, ssl.create_default_context(cadata=public.decode())


class SkillHost:
    """``pages`` maps host/path to bytes, to another address to redirect to, or to a status."""

    def __init__(self) -> None:
        self.pages: dict[str, bytes | str | int] = {}
        self.asked: list[str] = []

    async def answer(self, request: web.Request) -> web.Response:
        address = request.host + request.path
        self.asked.append(address)
        page = self.pages.get(address, 404)
        if isinstance(page, str):
            return web.Response(status=302, headers={"Location": page})
        if isinstance(page, int):
            return web.Response(status=page)
        return web.Response(body=page)


@asynccontextmanager
async def skill_host(monkeypatch: pytest.MonkeyPatch, folder: Path) -> AsyncIterator[SkillHost]:
    host = SkillHost()
    app = web.Application()
    app.router.add_get("/{path:.*}", host.answer)
    names = ["github.com", "gitlab.com", "codeload.github.com", "skills.example"]
    server_side, client_side = _certificate(folder, names)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server(ssl=server_side)
    try:

        async def local(name: str, port: int, family: object) -> list[tuple[str, int, object]]:
            del port
            assert name in names
            return [("127.0.0.1", server.port or 0, family)]

        monkeypatch.setattr(transport, "_resolve", local)
        monkeypatch.setattr(fetch, "TLS", client_side)
        yield host
    finally:
        await server.close()
