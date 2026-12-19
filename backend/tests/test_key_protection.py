"""Key files protected by a certificate, and the hosted preset that requires them.

Ports the certificate half of KeyRingProtection: SecretVaultExtensions.AddDroverSecretVault
(DataProtection:CertificatePath and DataProtection:CertificateKeyPath, PEM, the key may be in the
certificate's file), DeploymentPolicySetup.Validate (the fact the policy is checked against) and
PolicyStartupTests (a hosted server without a certificate does not start and names the rule).
"""

import asyncio
import base64
import datetime
import os
import sys
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

import drover.__main__ as entry
from drover.config import ticket_keys
from drover.data import DatabasePool
from drover.policy import PolicyError
from drover.startup import ListeningServer, load_policy
from drover.vault import Vault
from drover.vault_protection import KeyProtection, KeyProtectionError, protect

_PATH = "DataProtection__CertificatePath"
_KEY = "DataProtection__CertificateKeyPath"


def _private(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    path.chmod(0o600)
    return path


def _certificate(
    key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey,
) -> bytes:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "drover key ring test")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM)


def _key_pem(key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Keys:
    """A certificate, its key in a separate file, and both key files of this server."""

    def __init__(self, root: Path, key: rsa.RSAPrivateKey) -> None:
        self.certificate_pem = _certificate(key)
        self.certificate = root / "ring.crt"
        self.certificate.write_bytes(self.certificate_pem)
        self.key = _private(root / "ring.key", _key_pem(key))
        self.vault_key = os.urandom(32)
        self.vault_line = base64.urlsafe_b64encode(self.vault_key)
        self.ticket_line = Fernet.generate_key()
        self.vault_plain = _private(root / "vault.keys", self.vault_line + b"\n")
        self.tickets_plain = _private(root / "ticket.keys", self.ticket_line + b"\n")
        self.vault_protected = _private(
            root / "vault.protected", protect(self.certificate_pem, self.vault_plain.read_bytes())
        )
        self.tickets_protected = _private(
            root / "ticket.protected",
            protect(self.certificate_pem, self.tickets_plain.read_bytes()),
        )

    def env(self, *, protected: bool = True) -> dict[str, str]:
        files = (
            (self.vault_protected, self.tickets_protected)
            if protected
            else (self.vault_plain, self.tickets_plain)
        )
        env = {"DROVER_VAULT_KEYS_FILE": str(files[0]), "DROVER_TICKET_KEYS_FILE": str(files[1])}
        if protected:
            env |= {_PATH: str(self.certificate), _KEY: str(self.key)}
        return env


@pytest.fixture
def keys(tmp_path: Path, rsa_key: rsa.RSAPrivateKey) -> Keys:
    return Keys(tmp_path, rsa_key)


def _refusal(start: Callable[[], object]) -> str:
    with pytest.raises(KeyProtectionError) as failure:
        start()
    return str(failure.value)


# The key files and the certificate.


def test_without_a_certificate_the_key_files_are_read_as_they_are(keys: Keys) -> None:
    protection = KeyProtection.load(keys.env(protected=False))

    assert not protection.protected
    assert protection.unwrap("DROVER_VAULT_KEYS_FILE", keys.vault_plain.read_bytes()) == [
        keys.vault_line
    ]


def test_a_protected_key_file_holds_no_key_in_the_clear_and_opens_with_the_certificate(
    keys: Keys,
) -> None:
    protected = keys.vault_protected.read_bytes()
    assert keys.vault_line not in protected
    assert keys.vault_key not in protected
    # Each wrap is randomized, so the same key never looks the same twice.
    assert protect(keys.certificate_pem, keys.vault_plain.read_bytes()) != protected

    protection = KeyProtection.load(keys.env())

    assert protection.protected
    assert protection.unwrap("DROVER_VAULT_KEYS_FILE", protected) == [keys.vault_line]


def test_the_vault_and_ticket_keys_load_through_the_certificate(keys: Keys) -> None:
    env = keys.env()
    protection = KeyProtection.load(env)
    plain = Vault([keys.vault_key])
    sealed = plain.seal(*(_ids()), "model_key", "value")

    for name, value in env.items():
        os.environ[name] = value
    try:
        assert Vault.load(protection).open(*(_ids()), "model_key", sealed) == "value"
        # Without an argument, the vault reads the protection settings itself, as the push
        # channel and the cutover tools load it.
        assert Vault.load().open(*(_ids()), "model_key", sealed) == "value"
        tickets = ticket_keys(protection)
        assert Fernet(keys.ticket_line).decrypt(tickets.protect("p", (), b"x").encode() + b"==")
    finally:
        for name in env:
            os.environ.pop(name, None)


def _ids() -> tuple[UUID, UUID, UUID]:
    return UUID(int=1), UUID(int=2), UUID(int=3)


def test_the_key_may_be_in_the_certificate_file_as_on_the_reference_server(
    keys: Keys, tmp_path: Path
) -> None:
    both = _private(tmp_path / "both.pem", keys.certificate_pem + keys.key.read_bytes())

    protection = KeyProtection.load({_PATH: str(both), _KEY: "  "})

    assert protection.unwrap("x", keys.vault_protected.read_bytes()) == [keys.vault_line]


def test_settings_are_read_whatever_their_letter_case(keys: Keys) -> None:
    env = {_PATH.upper(): str(keys.certificate), _KEY.lower(): str(keys.key)}

    assert KeyProtection.load(env).protected


def test_a_key_left_in_the_clear_beside_protected_ones_stops_the_start(
    keys: Keys, tmp_path: Path
) -> None:
    mixed = keys.vault_protected.read_bytes() + keys.vault_line + b"\n"
    protection = KeyProtection.load(keys.env())

    message = _refusal(lambda: protection.unwrap("DROVER_VAULT_KEYS_FILE", mixed))

    assert "DROVER_VAULT_KEYS_FILE" in message
    assert "not protected" in message
    assert keys.vault_line.decode() not in message


def test_protected_keys_without_the_certificate_stop_the_start_and_name_the_settings(
    keys: Keys,
) -> None:
    protection = KeyProtection.load({})

    message = _refusal(
        lambda: protection.unwrap("DROVER_VAULT_KEYS_FILE", keys.vault_protected.read_bytes())
    )

    assert _PATH in message
    assert _KEY in message


def test_keys_protected_by_another_certificate_do_not_open(keys: Keys, tmp_path: Path) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certificate = tmp_path / "other.crt"
    certificate.write_bytes(_certificate(other))
    key = _private(tmp_path / "other.key", _key_pem(other))
    protection = KeyProtection.load({_PATH: str(certificate), _KEY: str(key)})

    message = _refusal(lambda: protection.unwrap("X_FILE", keys.vault_protected.read_bytes()))

    assert "X_FILE" in message
    assert _PATH in message


def test_a_key_that_is_not_the_certificates_own_is_refused(keys: Keys, tmp_path: Path) -> None:
    other = _private(
        tmp_path / "other.key",
        _key_pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    )

    message = _refusal(lambda: KeyProtection.load({_PATH: str(keys.certificate), _KEY: str(other)}))

    assert _KEY in message
    assert "certificate" in message


@pytest.mark.parametrize(
    "problem",
    ["missing", "no key", "open to others", "not a certificate", "elliptic curve"],
)
def test_a_certificate_the_server_cannot_use_stops_the_start_and_names_the_setting(
    keys: Keys, tmp_path: Path, problem: str
) -> None:
    certificate, key = keys.certificate, keys.key
    if problem == "missing":
        certificate = tmp_path / "absent.crt"
    elif problem == "no key":
        key = tmp_path / "absent.key"
    elif problem == "open to others":
        key.chmod(0o644)
    elif problem == "not a certificate":
        certificate = _private(tmp_path / "junk.crt", b"not a certificate")
    else:
        curve = ec.generate_private_key(ec.SECP256R1())
        certificate = tmp_path / "ec.crt"
        certificate.write_bytes(_certificate(curve))
        key = _private(tmp_path / "ec.key", _key_pem(curve))

    message = _refusal(lambda: KeyProtection.load({_PATH: str(certificate), _KEY: str(key)}))

    assert "DataProtection__Certificate" in message
    assert str(tmp_path) not in message


def test_the_protect_command_writes_only_protected_keys(keys: Keys) -> None:
    import subprocess

    done = subprocess.run(
        [sys.executable, "-m", "drover.vault_protection"],
        input=keys.vault_plain.read_bytes(),
        capture_output=True,
        env={**os.environ, _PATH: str(keys.certificate)},
        check=True,
        timeout=60,
    )

    assert keys.vault_line not in done.stdout
    assert KeyProtection.load(keys.env()).unwrap("x", done.stdout) == [keys.vault_line]


# The policy fact comes from the certificate this server actually loaded.


def test_the_hosted_policy_is_met_only_by_a_loaded_certificate(keys: Keys) -> None:
    env = {"DROVER_POLICY": "hosted", **keys.env()}

    policy, protection = load_policy(env)

    assert protection.protected
    assert policy.values["KeyRingProtection"] == "CertificateOrKeyService"
    with pytest.raises(PolicyError) as failure:
        load_policy({"DROVER_POLICY": "hosted", **keys.env(protected=False)})
    assert str(failure.value) == (
        "KeyRingProtection requires a certificate: set DataProtection__CertificatePath and "
        "DataProtection__CertificateKeyPath."
    )


# The hosted preset, booted: the serving process from its entry point to a listening socket.


async def _boot(
    monkeypatch: pytest.MonkeyPatch, pool: DatabasePool, env: dict[str, str], *, refused: bool
) -> tuple[int, int | None]:
    """Runs the serving process with ``env`` only and asks /health/live once it listens.

    A start that is refused goes through ``main``, which prints the reason. One that is not runs
    on this test's event loop, where the test's pool lives.
    """
    for name in list(os.environ):
        # The test database setting stays: the pool below opens more connections through it.
        if name != "DROVER_TEST_POSTGRES" and name.lower().startswith(
            ("drover", "database__", "dataprotection__", "connectionstrings")
        ):
            monkeypatch.delenv(name)
    base = {
        "Database__Host": "127.0.0.1",
        # The pool is replaced below by the test's own, which acts as drover_app.
        "Database__AppPassword": "not-used-by-this-test",
        "DROVER_BIND": "127.0.0.1",
        "DROVER_PORT": "0",
    }
    for name, value in (base | env).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["drover"])

    async def opened(*args: object, **kwargs: object) -> DatabasePool:
        return pool

    async def kept() -> None:
        return None

    monkeypatch.setattr(DatabasePool, "open", opened)
    monkeypatch.setattr(pool, "close", kept)
    answered: list[int] = []

    class Probe(ListeningServer):
        async def startup(self, sockets: object = None) -> None:
            await super().startup(sockets=None)
            port = self.servers[0].sockets[0].getsockname()[1]

            async def ask() -> None:
                try:
                    async with httpx.AsyncClient(trust_env=False) as client:
                        live = await client.get(f"http://127.0.0.1:{port}/health/live")
                    answered.append(live.status_code)
                finally:
                    self.should_exit = True

            self.probe = asyncio.create_task(ask())

    monkeypatch.setattr(entry, "ListeningServer", Probe)
    start = asyncio.to_thread(entry.main) if refused else entry.run()
    code = await asyncio.wait_for(start, 60)
    return code, answered[0] if answered else None


async def test_the_hosted_preset_starts_with_its_key_files_protected_by_a_certificate(
    monkeypatch: pytest.MonkeyPatch, app_pool: DatabasePool, keys: Keys
) -> None:
    code, live = await _boot(
        monkeypatch, app_pool, {"DROVER_POLICY": "hosted", **keys.env()}, refused=False
    )

    assert (code, live) == (0, 200)


async def test_the_hosted_preset_refuses_to_start_without_the_certificate_and_names_the_rule(
    monkeypatch: pytest.MonkeyPatch,
    app_pool: DatabasePool,
    keys: Keys,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, live = await _boot(
        monkeypatch,
        app_pool,
        {"DROVER_POLICY": "hosted", **keys.env(protected=False)},
        refused=True,
    )

    assert (code, live) == (1, None)
    assert capsys.readouterr().err == (
        "Drover startup failed. KeyRingProtection requires a certificate: set "
        "DataProtection__CertificatePath and DataProtection__CertificateKeyPath.\n"
    )


async def test_the_hosted_preset_refuses_key_files_left_in_the_clear_beside_a_certificate(
    monkeypatch: pytest.MonkeyPatch, app_pool: DatabasePool, keys: Keys
) -> None:
    env = keys.env() | {"DROVER_TICKET_KEYS_FILE": str(keys.tickets_plain)}

    # The ticket keys are read once the database is reached, so this start runs on this test's
    # loop; main() prints KeyProtectionError as it prints the policy refusal above.
    with pytest.raises(KeyProtectionError) as failure:
        await _boot(monkeypatch, app_pool, {"DROVER_POLICY": "hosted", **env}, refused=False)

    assert str(failure.value).startswith("DROVER_TICKET_KEYS_FILE holds a key that is not")
    assert keys.ticket_line.decode() not in str(failure.value)
