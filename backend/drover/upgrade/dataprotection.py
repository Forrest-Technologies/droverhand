"""Read what the .NET server sealed with ASP.NET Core Data Protection, without .NET.

Only the decrypting half, and only for what the .NET server stored: its key ring in a folder of
``key-<id>.xml`` files, plain or encrypted to an X.509 certificate (XML encryption), and payloads
from the default authenticated encryptor (AES-CBC with an HMAC, keys derived with SP 800-108
counter mode over HMAC-SHA512). The layout follows the Data Protection source
(KeyRingBasedDataProtector, ManagedAuthenticatedEncryptor, ManagedSP800_108_CTR_HMACSHA512,
EncryptedXmlDecryptor); tests/test_dotnet_upgrade.py checks it against payloads the real
.NET 11 library produced.

Used once, by the upgrade from the .NET server (drover/upgrade). The serving code never reads
the old key ring.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import stat
import struct
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# The application name the .NET server set (SetApplicationName("Drover")). The provider it
# registers is already a protector for this purpose, so it is the first purpose of every payload.
APPLICATION = "Drover"
SECRET_PURPOSE = "Drover.Secrets.v1 / {space} / {secret}"  # noqa: S105 - a purpose, not a value
PUSH_PURPOSE = "Drover.Push.WebPushKeys.v1"

_MAGIC = b"\x09\xf0\xc9\xf0"
_KEY_MODIFIER = 16
_BLOCK = 16
_RING_FILE_LIMIT = 64 * 1024
_DP_NS = "{http://schemas.asp.net/2015/03/dataProtection}"
_ENC_NS = "{http://www.w3.org/2001/04/xmlenc#}"
_SIG_NS = "{http://www.w3.org/2000/09/xmldsig#}"
_ENCRYPTION = {"AES_128_CBC": 16, "AES_192_CBC": 24, "AES_256_CBC": 32}
_VALIDATION = {"HMACSHA256": hashlib.sha256, "HMACSHA512": hashlib.sha512}
_XML_CIPHERS = {
    "http://www.w3.org/2001/04/xmlenc#aes128-cbc": 16,
    "http://www.w3.org/2001/04/xmlenc#aes192-cbc": 24,
    "http://www.w3.org/2001/04/xmlenc#aes256-cbc": 32,
}
_RSA_1_5 = "http://www.w3.org/2001/04/xmlenc#rsa-1_5"
_RSA_OAEP = "http://www.w3.org/2001/04/xmlenc#rsa-oaep-mgf1p"


class KeyRingError(ValueError):
    """The key ring or a payload cannot be read. The message never holds key material or data."""


def _kdf(kdk: bytes, label: bytes, context: bytes, length: int) -> bytes:
    """NIST SP 800-108 counter mode, HMAC-SHA512 PRF, 32-bit counter and length, as .NET does."""
    out = b""
    counter = 1
    fixed = label + b"\x00" + context + struct.pack(">I", length * 8)
    while len(out) < length:
        out += hmac.new(kdk, struct.pack(">I", counter) + fixed, hashlib.sha512).digest()
        counter += 1
    return out[:length]


def _aes_cbc(key: bytes, iv: bytes, data: bytes, *, encrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    if encrypt:
        padder = padding.PKCS7(128).padder()
        context = cipher.encryptor()
        return context.update(padder.update(data) + padder.finalize()) + context.finalize()
    context = cipher.decryptor()
    padded = context.update(data) + context.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def _write_7bit(value: int) -> bytes:
    """BinaryWriter.Write7BitEncodedInt."""
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def additional_data(key_id: UUID, purposes: Sequence[str]) -> bytes:
    """The authenticated data KeyRingBasedDataProtector binds into every payload:
    magic, key id, purpose count (32-bit big-endian), then each purpose as a 7-bit encoded
    UTF-8 byte count and the bytes."""
    out = _MAGIC + key_id.bytes_le + struct.pack(">i", len(purposes))
    for purpose in purposes:
        encoded = purpose.encode("utf-8")
        out += _write_7bit(len(encoded)) + encoded
    return out


@dataclass(frozen=True, slots=True)
class _Key:
    master: bytes = field(repr=False)
    encryption: int
    validation: str

    def _header(self) -> bytes:
        digest = _VALIDATION[self.validation]().digest_size
        keys = _kdf(b"", b"", b"", self.encryption + digest)
        empty = _aes_cbc(keys[: self.encryption], bytes(_BLOCK), b"", encrypt=True)
        mac = hmac.new(keys[self.encryption :], b"", _VALIDATION[self.validation]).digest()
        return (
            b"\x00\x00"
            + struct.pack(">IIII", self.encryption, _BLOCK, digest, digest)
            + empty
            + mac
        )

    def decrypt(self, data: bytes, aad: bytes) -> bytes:
        algorithm = _VALIDATION[self.validation]
        digest = algorithm().digest_size
        if len(data) < _KEY_MODIFIER + _BLOCK + _BLOCK + digest:
            raise KeyRingError("The payload is too short")
        modifier = data[:_KEY_MODIFIER]
        iv = data[_KEY_MODIFIER : _KEY_MODIFIER + _BLOCK]
        body = data[_KEY_MODIFIER + _BLOCK : -digest]
        keys = _kdf(self.master, aad, self._header() + modifier, self.encryption + digest)
        expected = hmac.new(keys[self.encryption :], iv + body, algorithm).digest()
        if not hmac.compare_digest(expected, data[-digest:]):
            raise KeyRingError("The payload does not verify")
        try:
            return _aes_cbc(keys[: self.encryption], iv, body, encrypt=False)
        except ValueError:
            raise KeyRingError("The payload does not decrypt") from None


def _decrypt_xml(element: ET.Element, private: rsa.RSAPrivateKey | None) -> ET.Element:
    """EncryptedXmlDecryptor: the element an X.509 certificate's key encrypted."""
    if private is None:
        raise KeyRingError(
            "The .NET key ring is encrypted to a certificate: set DataProtection__CertificatePath "
            "(and DataProtection__CertificateKeyPath) to the certificate the .NET server used"
        )
    data = element.find(f"{_ENC_NS}EncryptedData")
    method = None if data is None else data.find(f"{_ENC_NS}EncryptionMethod")
    wrapped = None if data is None else data.find(f"{_SIG_NS}KeyInfo/{_ENC_NS}EncryptedKey")
    if data is None or method is None or wrapped is None:
        raise KeyRingError("The .NET key ring holds an encrypted key this upgrade cannot read")
    size = _XML_CIPHERS.get(method.get("Algorithm", ""))
    transport = wrapped.find(f"{_ENC_NS}EncryptionMethod")
    session_text = wrapped.findtext(f"{_ENC_NS}CipherData/{_ENC_NS}CipherValue")
    body_text = data.findtext(f"{_ENC_NS}CipherData/{_ENC_NS}CipherValue")
    if size is None or transport is None or not session_text or not body_text:
        raise KeyRingError("The .NET key ring holds an encrypted key this upgrade cannot read")
    algorithm = transport.get("Algorithm")
    scheme: rsa_padding.AsymmetricPadding
    if algorithm == _RSA_1_5:
        scheme = rsa_padding.PKCS1v15()
    elif algorithm == _RSA_OAEP:
        scheme = rsa_padding.OAEP(rsa_padding.MGF1(hashes.SHA1()), hashes.SHA1(), None)  # noqa: S303
    else:
        raise KeyRingError("The .NET key ring holds an encrypted key this upgrade cannot read")
    try:
        session = private.decrypt(base64.b64decode(session_text), scheme)
        body = base64.b64decode(body_text)
    except (ValueError, binascii.Error):
        raise KeyRingError(
            "The .NET key ring was not encrypted to the certificate in "
            "DataProtection__CertificatePath"
        ) from None
    if len(session) != size or len(body) < 2 * _BLOCK or len(body) % _BLOCK:
        raise KeyRingError("The .NET key ring holds an encrypted key this upgrade cannot read")
    cipher = Cipher(algorithms.AES(session), modes.CBC(body[:_BLOCK])).decryptor()
    plain = cipher.update(body[_BLOCK:]) + cipher.finalize()
    # EncryptedXml pads with ISO 10126: the last byte is the count, the rest is random.
    count = plain[-1]
    if not 1 <= count <= _BLOCK:
        raise KeyRingError("The .NET key ring holds an encrypted key this upgrade cannot read")
    try:
        return ET.fromstring(plain[:-count])  # noqa: S314 - the server's own key ring
    except ET.ParseError:
        raise KeyRingError(
            "The .NET key ring holds an encrypted key this upgrade cannot read"
        ) from None


def _master(descriptor: ET.Element, private: rsa.RSAPrivateKey | None) -> bytes:
    element = descriptor.find("masterKey")
    if element is None:
        secret = descriptor.find(f"{_DP_NS}encryptedSecret")
        if secret is None:
            raise KeyRingError("A .NET key has no master key")
        element = _decrypt_xml(secret, private)
        if element.tag != "masterKey":
            raise KeyRingError("A .NET key has no master key")
    value = element.findtext("value")
    try:
        return base64.b64decode(value or "", validate=True)
    except binascii.Error:
        raise KeyRingError("A .NET key's master key is not readable") from None


def _read(path: Path) -> bytes:
    """A ring file, not through a link. The ring is the .NET server's own folder on its own
    volume; expat (Python 3.13) neither fetches external entities nor expands them without bound.
    """
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Not a file")
        data = stream.read(_RING_FILE_LIMIT + 1)
    if not 0 < len(data) <= _RING_FILE_LIMIT:
        raise ValueError("Invalid key file length")
    return data


@dataclass(frozen=True, slots=True)
class KeyRing:
    """The .NET server's keys by id."""

    keys: dict[UUID, _Key] = field(repr=False)

    @classmethod
    def load(cls, folder: Path, private: rsa.RSAPrivateKey | None = None) -> KeyRing:
        """Every ``key-*.xml`` in ``folder``. Revoked or expired keys still open old payloads:
        nothing the .NET server stored is left behind."""
        keys: dict[UUID, _Key] = {}
        for path in sorted(folder.glob("key-*.xml")):
            try:
                root = ET.fromstring(_read(path))  # noqa: S314 - see _read
            except (ET.ParseError, OSError, ValueError):
                raise KeyRingError(f"{path.name} is not a .NET key") from None
            try:
                identifier = UUID(root.get("id", ""))
            except ValueError:
                raise KeyRingError(f"{path.name} is not a .NET key") from None
            outer = root.find("descriptor")
            inner = None if outer is None else outer.find("descriptor")
            if root.tag != "key" or root.get("version") != "1" or inner is None:
                raise KeyRingError(f"{path.name} is not a .NET key")
            deserializer = "" if outer is None else outer.get("deserializerType", "")
            if "AuthenticatedEncryptorDescriptorDeserializer" not in deserializer or (
                (encryption := inner.find("encryption")) is None
                or (validation := inner.find("validation")) is None
                or encryption.get("algorithm") not in _ENCRYPTION
                or validation.get("algorithm") not in _VALIDATION
            ):
                raise KeyRingError(
                    f"{path.name} uses an algorithm the .NET server's default configuration never "
                    "chose; this upgrade cannot read it"
                )
            keys[identifier] = _Key(
                _master(inner, private),
                _ENCRYPTION[encryption.get("algorithm", "")],
                validation.get("algorithm", ""),
            )
        return cls(keys)

    def unprotect(self, payload: bytes, purposes: Sequence[str]) -> bytes:
        if len(payload) < 20 or payload[:4] != _MAGIC:
            raise KeyRingError("Not a .NET Data Protection payload")
        identifier = UUID(bytes_le=payload[4:20])
        key = self.keys.get(identifier)
        if key is None:
            raise KeyRingError("The payload's key is not in the .NET key ring")
        return key.decrypt(payload[20:], additional_data(identifier, purposes))

    def secret(self, space: UUID, secret: UUID, ciphertext: bytes) -> str:
        """DataProtectionSecretVault.Reveal."""
        purpose = SECRET_PURPOSE.format(space=space, secret=secret)
        try:
            return self.unprotect(ciphertext, (APPLICATION, purpose)).decode("utf-8")
        except UnicodeDecodeError:
            raise KeyRingError("A secret is not text") from None

    def text(self, protected: str, purpose: str) -> str:
        """IDataProtector.Unprotect(string): base64url in, UTF-8 text out."""
        cleaned = protected.strip()
        try:
            raw = base64.urlsafe_b64decode(cleaned + "=" * (-len(cleaned) % 4))
            return self.unprotect(raw, (APPLICATION, purpose)).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise KeyRingError("Not a .NET Data Protection text payload") from None


def is_protected(payload: bytes) -> bool:
    return payload[:4] == _MAGIC
