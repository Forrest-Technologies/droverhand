"""Web Push single-record encryption (RFC 8291) and VAPID (RFC 8292)."""

import base64
import json
import logging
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

_LOG = logging.getLogger(__name__)
_FILE = "web-push-keys"
_KIND = "web_push_signing_key"
_NOBODY = UUID(int=0)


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


def _create(path: Path, vault: Vault) -> None:
    """Store a new sealed signing key under ``path``, unless another process stores one first.

    The key is written whole to a file of its own, readable by this account only, and then
    linked under the stored name. The link is the insert that decides the winner: it fails
    when a key is there already (a rename would replace it), so the API and the worker
    starting together never hold different keys, and a reader never sees half a file.
    """
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    sealed = vault.seal(_NOBODY, _NOBODY, _NOBODY, _KIND, encode(number.to_bytes(32, "big")))
    draft = path.with_name(f"{path.name}.{secrets.token_hex(16)}")
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(sealed)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(draft, path, follow_symlinks=False)
        except FileExistsError:
            _LOG.info("Another server process made the Web Push key first; using it.")
        else:
            _LOG.info("Made the server's Web Push key.")
    finally:
        os.unlink(draft)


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
    def load(cls, vault: Vault | None = None) -> "Channel|None":
        """The server's push channel, with its key made at first start; None when push is off.

        As the previous server: push needs the public https address, which is the contact a
        push service sees. The key is kept sealed under the vault's keys, beside them unless
        DROVER_PUSH_KEY_FILE names another place, so one backup holds both. A file that is
        there is never replaced: a new key would cut off every device that subscribed with
        the old one. One that cannot be read stops the start and is never made again behind
        the operator's back.

        ``vault`` is the vault the process already loaded, so its keys and the certificate that
        protects them are read once at start. Without it they are read here.
        """
        public = os.getenv("DROVER_PUBLIC_URL", "").strip()
        if not public.lower().startswith("https://"):
            _LOG.info(
                "Notifications are off: they need DROVER_PUBLIC_URL set to the https address "
                "people open DroverHand at."
            )
            return None
        subject = str(address(public).origin())
        named = os.getenv("DROVER_PUSH_KEY_FILE")
        path = Path(named) if named else Path(os.environ["DROVER_VAULT_KEYS_FILE"]).parent / _FILE
        if vault is None:
            vault = Vault.load()
        if not os.path.lexists(path):
            try:
                _create(path, vault)
            except OSError as failure:
                _LOG.error(
                    "Notifications are off: the server cannot write its Web Push key to %s "
                    "(%s). Make that folder writable by the server, then start it again.",
                    path.parent,
                    type(failure).__name__,
                )
                return None
        raw = private_bytes(path)
        # The key is kept under the vault's keys, as the previous server kept it under its key
        # ring. A bare key on disk is refused; cutover/README.md says how an existing one is sealed.
        if not raw.startswith(b"DHV1"):
            raise ValueError("DROVER_PUSH_KEY_FILE must hold the sealed push signing key")
        value = decode(vault.open(_NOBODY, _NOBODY, _NOBODY, _KIND, raw))
        if len(value) != 32:
            raise ValueError("Invalid push signing key")
        return cls(ec.derive_private_key(int.from_bytes(value, "big"), ec.SECP256R1()), subject)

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
                if result.status in {404, 410}:
                    return 410
                if result.status in {400, 401, 403}:
                    # Request or sender rejection does not establish that the subscription expired.
                    return result.status
                return 204 if 200 <= result.status < 300 else 503
        except ValueError:
            return 410
        except (aiohttp.ClientError, OSError) as failure:
            # An address this server's outbound policy refuses will never be delivered to, so
            # the subscription is gone, as the previous server answered; retrying would only
            # knock on it again.
            return 410 if _blocked(failure) else 503


def _blocked(failure: BaseException) -> bool:
    """Whether the outbound policy refused the address, however aiohttp wrapped the refusal."""
    seen: BaseException | None = failure
    for _ in range(8):
        if seen is None:
            return False
        if isinstance(seen, OutboundBlockedError) or isinstance(
            getattr(seen, "os_error", None), OutboundBlockedError
        ):
            return True
        seen = seen.__cause__ or seen.__context__
    return False
