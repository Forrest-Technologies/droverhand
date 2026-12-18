"""Web Push single-record encryption (RFC 8291) and VAPID (RFC 8292)."""

import base64
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

import aiohttp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from yarl import URL

from drover.keys import private_bytes
from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host
from drover.vault import Vault


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode(value: str) -> bytes:
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def address(endpoint: str) -> URL:
    if (
        len(endpoint) > 2048
        or not endpoint.isascii()
        or any(c.isspace() or ord(c) < 32 for c in endpoint)
    ):
        raise ValueError("Invalid address")
    url = URL(endpoint)
    host = url.raw_host or ""
    if (
        url.scheme != "https"
        or not host
        or url.user is not None
        or url.fragment
        or "%" in host
        or host.rstrip(".").lower() == "localhost"
        or not url.port
    ):
        raise ValueError("Invalid address")
    try:
        outbound_host(endpoint, allow_private_network=False)
    except (ValueError, OutboundBlockedError):
        raise ValueError("Invalid address") from None
    return url


def subscription(
    endpoint: str, key: str, auth: str
) -> tuple[URL, ec.EllipticCurvePublicKey, bytes]:
    if len(key) > 128 or len(auth) > 64:
        raise ValueError("Invalid subscription")
    raw, secret = decode(key), decode(auth)
    if len(raw) != 65 or len(secret) != 16:
        raise ValueError("Invalid subscription")
    return (
        address(endpoint),
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw),
        secret,
    )


def encrypt(
    payload: bytes,
    receiver: ec.EllipticCurvePublicKey,
    auth: bytes,
    ephemeral: ec.EllipticCurvePrivateKey,
    salt: bytes,
) -> bytes:
    if len(payload) > 3993 or len(salt) != 16 or len(auth) != 16:
        raise ValueError("Invalid Web Push record")
    public = _public(ephemeral.public_key())
    shared = ephemeral.exchange(ec.ECDH(), receiver)
    info = b"WebPush: info\x00" + _public(receiver) + public
    ikm = HKDF(hashes.SHA256(), 32, auth, info).derive(shared)
    key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    return (
        salt
        + b"\x00\x00\x10\x00\x41"
        + public
        + AESGCM(key).encrypt(nonce, payload + b"\x02", None)
    )


def _public(key: ec.EllipticCurvePublicKey) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


@dataclass(frozen=True, slots=True)
class Channel:
    key: ec.EllipticCurvePrivateKey = field(repr=False)
    subject: str

    @property
    def public(self) -> str:
        return encode(_public(self.key.public_key()))

    @classmethod
    def load(cls) -> "Channel|None":
        path = os.getenv("DROVER_PUSH_KEY_FILE")
        if not path:
            return None
        raw = private_bytes(Path(path))
        # The key is kept under the vault's keys, as the previous server kept it under its key
        # ring. A bare key on disk is refused; cutover/README.md says how an existing one is sealed.
        if not raw.startswith(b"DHV1"):
            raise ValueError("DROVER_PUSH_KEY_FILE must hold the sealed push signing key")
        empty = UUID(int=0)
        value = decode(Vault.load().open(empty, empty, empty, "web_push_signing_key", raw))
        if len(value) != 32:
            raise ValueError("Invalid push signing key")
        return cls(
            ec.derive_private_key(int.from_bytes(value, "big"), ec.SECP256R1()),
            str(address(os.environ["DROVER_PUBLIC_URL"]).origin()),
        )

    def authorization(self, url: URL) -> str:
        header = encode(b'{"typ":"JWT","alg":"ES256"}')
        claims = encode(
            json.dumps(
                {"aud": str(url.origin()), "sub": self.subject, "exp": int(time.time()) + 3600},
                separators=(",", ":"),
            ).encode()
        )
        content = f"{header}.{claims}"
        r, s = decode_dss_signature(self.key.sign(content.encode(), ec.ECDSA(hashes.SHA256())))
        signature = encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={content}.{signature}, k={self.public}"

    async def send(
        self, endpoint: str, key: str, auth: str, user: UUID, kind: str, thread: UUID
    ) -> int:
        try:
            url, receiver, secret = subscription(endpoint, key, auth)
            data = json.dumps(
                {"kind": kind, "thread": str(thread), "user": str(user)}, separators=(",", ":")
            ).encode()
            body = encrypt(
                data,
                receiver,
                secret,
                ec.generate_private_key(ec.SECP256R1()),
                secrets.token_bytes(16),
            )
            headers = {
                "Authorization": self.authorization(url),
                "TTL": "86400",
                "Urgency": "high",
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
            }
            async with (
                aiohttp.ClientSession(
                    connector=guarded_connector(False),
                    cookie_jar=aiohttp.DummyCookieJar(),
                    trust_env=False,
                    auto_decompress=False,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as client,
                client.post(url, headers=headers, data=body, allow_redirects=False) as result,
            ):
                if result.status in {400, 404, 410}:
                    return 410
                return 204 if 200 <= result.status < 300 else 503
        except ValueError:
            return 410
        except (aiohttp.ClientError, OSError):
            return 503
