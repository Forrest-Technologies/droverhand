"""Protect the key files with a certificate, so the key files alone do not reveal a secret.

The reference server keeps its key ring apart from the database, so a database dump alone does
not reveal a secret, and with a certificate (DataProtection:CertificatePath, PEM; the key may be
in the same file or in DataProtection:CertificateKeyPath) it also encrypts the keys at rest
(SecretVaultExtensions.AddDroverSecretVault). This server's keys are DROVER_VAULT_KEYS_FILE and
DROVER_TICKET_KEYS_FILE. With the same two settings, every line of each is the key wrapped to the
certificate's RSA public key with OAEP and SHA-256, and only the certificate's private key opens
it. The hosted preset's KeyRingProtection rule requires this.

Write a protected file from a plain one with the certificate alone, never the private key::

    DataProtection__CertificatePath=ring.crt python -m drover.vault_protection < plain > protected

Every message names a setting, never a path or a key.
"""

import base64
import binascii
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from drover.keys import private_bytes

CERTIFICATE = "DataProtection__CertificatePath"
CERTIFICATE_KEY = "DataProtection__CertificateKeyPath"
# Eight lines of keys wrapped by an 8192-bit RSA key fit, as do a PEM certificate and its key.
FILE_LIMIT = 16384
_MARK = b"DHK1."
_OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
_SET_BOTH = f"set {CERTIFICATE} and {CERTIFICATE_KEY}"


class KeyProtectionError(ValueError):
    """A key file or certificate the server cannot start with. Names settings, never values."""


def _setting(env: Mapping[str, str], name: str) -> str:
    # Configuration names are read whatever their letter case, as on the reference server.
    found = [value for key, value in env.items() if key.lower() == name.lower()]
    if len(found) > 1:
        raise KeyProtectionError(f"{name} is set more than once.")
    return found[0].strip() if found else ""


def setting_path(name: str) -> Path | None:
    """A file named by one of the two settings in this process's environment, if it is set."""
    value = _setting(os.environ, name)
    return Path(value) if value else None


def _certificate(data: bytes) -> rsa.RSAPublicKey:
    """The public key of the PEM certificate in ``data``, which may hold other PEM blocks."""
    try:
        public = x509.load_pem_x509_certificate(data).public_key()
    except ValueError:
        raise KeyProtectionError(f"{CERTIFICATE} does not hold a PEM certificate.") from None
    if not isinstance(public, rsa.RSAPublicKey):
        # The reference server encrypts its key ring to the certificate as XML encryption does,
        # which takes RSA keys only.
        raise KeyProtectionError(f"{CERTIFICATE} must hold an RSA certificate.")
    return public


def _read(path: str, setting: str, *, private: bool) -> bytes:
    try:
        if private:
            return private_bytes(Path(path), FILE_LIMIT)
        with Path(path).open("rb") as stream:
            data = stream.read(FILE_LIMIT + 1)
    except PermissionError:
        raise KeyProtectionError(
            f"{setting} must be readable by the service account alone."
        ) from None
    except (OSError, ValueError):
        raise KeyProtectionError(f"{setting} names a file this server cannot read.") from None
    if not 0 < len(data) <= FILE_LIMIT:
        raise KeyProtectionError(f"{setting} names a file this server cannot read.")
    return data


def protect(certificate_pem: bytes, plain: bytes) -> bytes:
    """Each line of a plain key file wrapped to the certificate, one to a line."""
    public = _certificate(certificate_pem)
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    if not lines or any(line.startswith(_MARK) for line in lines):
        raise KeyProtectionError("Give the plain key file, one key to a line.")
    return b"".join(
        _MARK + base64.urlsafe_b64encode(public.encrypt(line, _OAEP)).rstrip(b"=") + b"\n"
        for line in lines
    )


@dataclass(frozen=True, slots=True)
class KeyProtection:
    """The certificate this server's key files are protected by, or None where they are not."""

    key: rsa.RSAPrivateKey | None = field(default=None, repr=False)

    @property
    def protected(self) -> bool:
        return self.key is not None

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "KeyProtection":
        """Reads and checks the certificate and its key, as the reference server does at start."""
        certificate_path = _setting(env, CERTIFICATE)
        key_path = _setting(env, CERTIFICATE_KEY)
        if not certificate_path:
            if key_path:
                raise KeyProtectionError(f"{CERTIFICATE_KEY} is set without {CERTIFICATE}.")
            return cls()
        if key_path:
            public = _certificate(_read(certificate_path, CERTIFICATE, private=False))
            pem, setting = _read(key_path, CERTIFICATE_KEY, private=True), CERTIFICATE_KEY
        else:
            # The key is in the certificate's own file, so that file is held as a key is.
            pem, setting = _read(certificate_path, CERTIFICATE, private=True), CERTIFICATE
            public = _certificate(pem)
        try:
            key = serialization.load_pem_private_key(pem, password=None)
        except (ValueError, TypeError):
            raise KeyProtectionError(
                f"{setting} does not hold an unencrypted PEM private key."
            ) from None
        if not isinstance(key, rsa.RSAPrivateKey) or (
            key.public_key().public_numbers() != public.public_numbers()
        ):
            raise KeyProtectionError(
                f"{setting} does not hold the private key of the certificate in {CERTIFICATE}."
            )
        return cls(key)

    def unwrap(self, setting: str, raw: bytes) -> list[bytes]:
        """The keys in a key file. With a certificate, every one of them must be wrapped to it."""
        lines = raw.splitlines()
        wrapped = [line.startswith(_MARK) for line in lines]
        if self.key is None:
            if any(wrapped):
                raise KeyProtectionError(f"{setting} is protected by a certificate: {_SET_BOTH}.")
            return lines
        if not all(wrapped):
            raise KeyProtectionError(
                f"{setting} holds a key that is not protected by the certificate in "
                f"{CERTIFICATE}. Protect the file with python -m drover.vault_protection."
            )
        keys = []
        for line in lines:
            text = line[len(_MARK) :]
            try:
                keys.append(
                    self.key.decrypt(
                        base64.urlsafe_b64decode(text + b"=" * (-len(text) % 4)), _OAEP
                    )
                )
            except (ValueError, binascii.Error):
                raise KeyProtectionError(
                    f"{setting} was not protected by the certificate in {CERTIFICATE}."
                ) from None
        return keys

    def read(self, setting: str, path: Path) -> list[bytes]:
        return self.unwrap(setting, private_bytes(path, FILE_LIMIT))


def main() -> int:
    try:
        path = setting_path(CERTIFICATE)
        if not path:
            raise KeyProtectionError(f"Set {CERTIFICATE} to the certificate to protect keys with.")
        certificate = _read(str(path), CERTIFICATE, private=False)
        sys.stdout.buffer.write(protect(certificate, sys.stdin.buffer.read(FILE_LIMIT)))
    except KeyProtectionError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
