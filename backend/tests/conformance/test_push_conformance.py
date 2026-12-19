"""Every Python push channel through the one push suite (push_suite.py), offline.

Ports WebPushConformanceTests.cs (PushPayloadTests): the Web Push channel posts over https to a
local server that answers with the recorded push service answers in
tests/Drover.Adapters.Tests/Fixtures/web-push. The device's keys are made here, so the test reads
the payload as the device would: by decrypting what reached the push service (RFC 8291).

The name push.example is answered by the loopback address, and the channel's connector trusts the
certificate made here for it, in place of .NET's message handler. For ``Blocked`` the channel keeps
its own checked connector and the name resolves to a private address, which that connector refuses.
"""

import datetime
import json
import secrets
import socket
import ssl
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from uuid import uuid4

import aiohttp
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import NameOID
from yarl import URL

pytest.register_assert_rewrite("push_suite")

from conformance_http import RecordedServer, Sent, load
from push_suite import (
    ALLOWED_HEADERS,
    CHECKS,
    PushRig,
    PushServiceAnswer,
    PushSubscription,
    ReceivedPush,
    Rig,
)

from drover.providers import transport
from drover.providers.transport import ValidatedResolver
from drover.push import channel as web_push
from drover.push.channel import Channel, encode

_HOST = "push.example"

_TRANSPORT_HEADERS = frozenset({"host", "accept", "accept-encoding", "user-agent"})
"""Headers aiohttp itself adds below the channel, as .NET's HttpClient adds Host below the handler
the .NET rig records at. They name the server and the client library, never the conversation."""


class Device:
    """A browser's side of a subscription: its key pair and secret, and the decryption a device
    does on arrival."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = secrets.token_bytes(16)
        self.user = uuid4()

    def subscription(self) -> PushSubscription:
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return PushSubscription(
            self.user, f"https://{_HOST}/send/device-1", encode(public), encode(self.auth)
        )

    def decrypt(self, body: bytes) -> str:
        """One aes128gcm record: salt, record size, the sender's key, then the sealed text."""
        salt, length = body[:16], body[20]
        sender_bytes, sealed = body[21 : 21 + length], body[21 + length :]
        sender = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender_bytes)
        shared = self.key.exchange(ec.ECDH(), sender)
        receiver = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        info = b"WebPush: info\x00" + receiver + sender_bytes
        ikm = HKDF(hashes.SHA256(), 32, self.auth, info).derive(shared)
        key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
        opened = AESGCM(key).decrypt(nonce, sealed, None)
        return opened[: opened.rindex(b"\x02")].decode()


@cache
def _certificate() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """A certificate made here for push.example: the server's context, and a client's that trusts
    it and nothing else."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, _HOST)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(_HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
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
    client = ssl.create_default_context(cadata=pem.decode())
    return server, client


def _answering(port: int) -> Callable[..., Awaitable[list[tuple[str, int, int]]]]:
    """Resolve push.example to the loopback address and the given port."""

    async def resolve(
        host: str, _: int, family: socket.AddressFamily
    ) -> list[tuple[str, int, int]]:
        assert host == _HOST, host
        return [("127.0.0.1", port, socket.AF_INET)]

    return resolve


def _received(server: RecordedServer, device: Device) -> list[ReceivedPush]:
    def one(sent: Sent) -> ReceivedPush:
        return ReceivedPush(sent.headers, device.decrypt(sent.body))

    return [one(sent) for sent in server.sent]


@asynccontextmanager
async def web_push_rig(answer: PushServiceAnswer) -> AsyncIterator[PushRig]:
    device = Device()
    channel = Channel(ec.generate_private_key(ec.SECP256R1()), "mailto:operator@example.invalid")
    allowed = ALLOWED_HEADERS | _TRANSPORT_HEADERS
    server_context, client_context = _certificate()
    with pytest.MonkeyPatch.context() as patch:
        if answer is PushServiceAnswer.BLOCKED:
            # The channel's own checked connector, asked to reach a private address.
            patch.setattr(transport, "_resolve", _answering(9))
            yield PushRig(channel, device.subscription(), allowed, list)
            return
        if answer is PushServiceAnswer.UNREACHABLE:
            # Nothing listens on port 1 of the loopback address.
            port, server = 1, None
        else:
            server = RecordedServer(load("web-push", answer.value), ssl=server_context)
            port = URL(await server.start()).port or 0
        patch.setattr(transport, "_resolve", _answering(port))
        patch.setattr(
            web_push,
            "guarded_connector",
            lambda _: aiohttp.TCPConnector(resolver=ValidatedResolver(True), ssl=client_context),
        )
        try:
            yield PushRig(
                channel,
                device.subscription(),
                allowed,
                (lambda: _received(server, device)) if server is not None else list,
            )
        finally:
            if server is not None:
                await server.close()


ADAPTERS: dict[str, Rig] = {"web_push": web_push_rig}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_push_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


# The Web Push channel's own checks (PushPayloadTests in WebPushConformanceTests.cs).


@pytest.mark.parametrize("kind", ["run.finished", "run.failed", "approval.waiting", "device.test"])
async def test_every_wake_up_is_sent_as_urgent_so_a_phone_in_deep_idle_wakes_for_it(
    kind: str,
) -> None:
    # A phone in deep idle is woken only by an urgent push; each wake-up is one the person sees.
    async with web_push_rig(PushServiceAnswer.ACCEPTED) as rig:
        to = rig.subscription
        await rig.channel.send(to.endpoint, to.key, to.auth, to.user, kind, uuid4())

        (received,) = rig.received()
        assert received.headers["Urgency"] == "high"


async def test_the_payload_never_contains_message_text() -> None:
    async with web_push_rig(PushServiceAnswer.ACCEPTED) as rig:
        to = rig.subscription
        await rig.channel.send(to.endpoint, to.key, to.auth, to.user, "run.finished", uuid4())

        (received,) = rig.received()
        payload = json.loads(received.payload)
        assert set(payload) == {"kind", "thread", "user"}
        assert not {"body", "botName", "replyText"} & set(payload)
