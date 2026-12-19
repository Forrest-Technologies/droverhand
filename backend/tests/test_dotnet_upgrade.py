"""The one-time upgrade from the .NET server: its Data Protection payloads, and the conversion of a
database in the .NET schema state.

tests/fixtures/dotnet_dataprotection.json was made by the real ASP.NET Core Data Protection of
.NET 11.0.1, configured as SecretVaultExtensions.cs and PushKeyStore.cs configure it, over a key
ring whose master keys are the public constants bytes(0..63) and bytes(64..127) and whose push
scalar is 1..32, so it holds no generated key. The ring files are written here from the constants.
The .NET schema state is the Drover.Data migration history alone (history.sql, which is that
history exported), with none of this server's migrations.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from conftest import connect_test_database
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import drover.upgrade.convert as convert_module
from drover import schema
from drover.data import TenantContext, TenantScope
from drover.push.channel import Channel
from drover.upgrade.convert import Result, UpgradeRefused, convert_push, upgrade
from drover.upgrade.dataprotection import PUSH_PURPOSE, KeyRing, KeyRingError
from drover.upgrade.state import REFUSAL, UpgradeRequired, classify, problem
from drover.vault import Vault

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "dotnet_dataprotection.json").read_text(encoding="utf-8")
)
_SECRETS = [case for case in _FIXTURE["cases"] if case["kind"] == "secret"]
_PUSH = next(case for case in _FIXTURE["cases"] if case["kind"] == "push")
_KINDS = ("model_key", "tool_header", "oauth_tokens", "model_key")
_EVERYONE = UUID(int=0)
_KEY_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<key id="{id}" version="1">
  <creationDate>{date}</creationDate>
  <activationDate>{date}</activationDate>
  <expirationDate>2099-01-01T00:00:00Z</expirationDate>
  <descriptor deserializerType="Microsoft.AspNetCore.DataProtection.AuthenticatedEncryption.\
ConfigurationModel.AuthenticatedEncryptorDescriptorDeserializer, Microsoft.AspNetCore.DataProtection, \
Version=11.0.0.0, Culture=neutral, PublicKeyToken=adb9793829ddae60">
    <descriptor>
      <encryption algorithm="AES_256_CBC" />
      <validation algorithm="HMACSHA256" />
      {secret}
    </descriptor>
  </descriptor>
</key>
"""
_MASTER = (
    '<masterKey p4:requiresEncryption="true" '
    'xmlns:p4="http://schemas.asp.net/2015/03/dataProtection">'
    "<value>{value}</value></masterKey>"
)
_KEYS = (
    ("0193a5f0-0000-7000-8000-0000000000e1", 0, "2026-01-01T00:00:00Z"),
    ("0193a5f0-0000-7000-8000-0000000000e2", 64, "2026-06-01T00:00:00Z"),
)


def _master_element(start: int) -> str:
    return _MASTER.format(value=base64.b64encode(bytes(range(start, start + 64))).decode())


def _write_ring(folder: Path, wrap: Any = None) -> None:
    folder.mkdir(mode=0o700, exist_ok=True)
    for identifier, start, date in _KEYS:
        element = _master_element(start)
        secret = wrap(element) if wrap else element
        path = folder / f"key-{identifier}.xml"
        path.write_text(_KEY_TEMPLATE.format(id=identifier, date=date, secret=secret))
        path.chmod(0o600)


def _encrypted_xml(public: rsa.RSAPublicKey, element: str, *, oaep: bool) -> str:
    """What EncryptedXml.Encrypt(element, certificate) writes, with ISO 10126 padding."""
    session, iv = os.urandom(32), os.urandom(16)
    data = element.encode()
    count = 16 - len(data) % 16
    padded = data + os.urandom(count - 1) + bytes([count])
    encryptor = Cipher(algorithms.AES(session), modes.CBC(iv)).encryptor()
    body = iv + encryptor.update(padded) + encryptor.finalize()
    if oaep:
        method = "http://www.w3.org/2001/04/xmlenc#rsa-oaep-mgf1p"
        wrapped = public.encrypt(
            session,
            rsa_padding.OAEP(rsa_padding.MGF1(hashes.SHA1()), hashes.SHA1(), None),  # noqa: S303
        )
    else:
        method = "http://www.w3.org/2001/04/xmlenc#rsa-1_5"
        wrapped = public.encrypt(session, rsa_padding.PKCS1v15())
    return (
        '<encryptedSecret decryptorType="Microsoft.AspNetCore.DataProtection.XmlEncryption.'
        'EncryptedXmlDecryptor" xmlns="http://schemas.asp.net/2015/03/dataProtection">'
        '<EncryptedData Type="http://www.w3.org/2001/04/xmlenc#Element" '
        'xmlns="http://www.w3.org/2001/04/xmlenc#">'
        '<EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc" />'
        '<KeyInfo xmlns="http://www.w3.org/2000/09/xmldsig#">'
        '<EncryptedKey xmlns="http://www.w3.org/2001/04/xmlenc#">'
        f'<EncryptionMethod Algorithm="{method}" />'
        f"<CipherData><CipherValue>{base64.b64encode(wrapped).decode()}</CipherValue></CipherData>"
        "</EncryptedKey></KeyInfo>"
        f"<CipherData><CipherValue>{base64.b64encode(body).decode()}</CipherValue></CipherData>"
        "</EncryptedData></encryptedSecret>"
    )


def _check_payloads(ring: KeyRing) -> None:
    for case in _SECRETS:
        cipher = base64.b64decode(case["cipher"])
        assert ring.secret(UUID(case["space"]), UUID(case["id"]), cipher) == case["plain"]
    assert ring.text(_PUSH["cipher"], PUSH_PURPOSE) == _PUSH["plain"]


def test_the_port_opens_what_dotnet_data_protection_sealed(tmp_path: Path) -> None:
    assert _FIXTURE["dotnet"].startswith("11.")
    _write_ring(tmp_path)
    ring = KeyRing.load(tmp_path)
    assert len(ring.keys) == 2
    # The first three were sealed under the first key, the last after a second key took over.
    _check_payloads(ring)


def test_a_payload_opens_only_for_its_own_purpose_and_bytes(tmp_path: Path) -> None:
    _write_ring(tmp_path)
    ring = KeyRing.load(tmp_path)
    case = _SECRETS[0]
    cipher = base64.b64decode(case["cipher"])
    # Copied to another row or another space, a secret does not open.
    with pytest.raises(KeyRingError):
        ring.secret(UUID(case["space"]), UUID(_SECRETS[1]["id"]), cipher)
    with pytest.raises(KeyRingError):
        ring.secret(UUID(_SECRETS[2]["space"]), UUID(case["id"]), cipher)
    for index in (25, len(cipher) - 40, len(cipher) - 1):
        tampered = bytearray(cipher)
        tampered[index] ^= 1
        with pytest.raises(KeyRingError):
            ring.secret(UUID(case["space"]), UUID(case["id"]), bytes(tampered))
    # A ring without the payload's key cannot open it.
    (tmp_path / f"key-{_KEYS[0][0]}.xml").unlink()
    with pytest.raises(KeyRingError, match="not in the .NET key ring"):
        KeyRing.load(tmp_path).secret(UUID(case["space"]), UUID(case["id"]), cipher)


@pytest.mark.parametrize("oaep", [False, True])
def test_a_ring_encrypted_to_a_certificate_opens_with_its_key(tmp_path: Path, oaep: bool) -> None:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _write_ring(tmp_path, lambda element: _encrypted_xml(private.public_key(), element, oaep=oaep))
    with pytest.raises(KeyRingError, match="DataProtection__CertificatePath"):
        KeyRing.load(tmp_path)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(KeyRingError):
        KeyRing.load(tmp_path, other)
    _check_payloads(KeyRing.load(tmp_path, private))


# The database in the .NET schema state, with sample rows and the .NET key folder.


async def _dotnet_database(name: str) -> asyncpg.Connection[Any]:
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
    finally:
        await admin.close()
    connection = await connect_test_database(name)
    await schema.configure_database(connection)
    await connection.execute("SET ROLE drover_owner")
    await connection.execute(schema._INTRO)
    for step in schema._STEPS:
        await schema._run(connection, step)
    await connection.execute("RESET ROLE")
    return connection


@pytest.fixture
async def dotnet() -> AsyncIterator[asyncpg.Connection[Any]]:
    name = "drover_py_" + uuid4().hex
    connection = await _dotnet_database(name)
    try:
        yield connection
    finally:
        await connection.close()
        admin = await connect_test_database("postgres")
        try:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        finally:
            await admin.close()


async def _seed(db: asyncpg.Connection[Any]) -> dict[str, UUID]:
    ids = {
        "owner": uuid4(),
        "model": uuid4(),
        "bot": uuid4(),
        "thread": uuid4(),
        "message": uuid4(),
    }
    await db.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
        email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
        two_factor_enabled,lockout_enabled,access_failed_count)
        VALUES($1,'upgrader','UPGRADER','owner@upgrade.test','OWNER@UPGRADE.TEST',true,$2,$3,
        false,false,false,0)""",
        ids["owner"],
        uuid4().hex,
        uuid4().hex,
    )
    for space in {UUID(case["space"]) for case in _SECRETS}:
        await db.execute(
            "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Upgrade',$2)",
            space,
            f"upgrade-{space.hex}",
        )
        await db.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
            uuid4(),
            space,
            ids["owner"],
        )
    space = UUID(_SECRETS[0]["space"])
    await db.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
        VALUES($1,$2,'Primary','openai','none','space','scripted','ready')""",
        ids["model"],
        space,
    )
    await db.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
        VALUES($1,$2,'Helper','helper','','',$3,'scripted','none','active',0,$4)""",
        ids["bot"],
        space,
        ids["model"],
        ids["owner"],
    )
    await db.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
        last_activity_at) VALUES($1,$2,$3,$4,$3,'chat',now())""",
        ids["thread"],
        space,
        ids["owner"],
        ids["bot"],
    )
    await db.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
        author_user_id,parts) VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
        ids["message"],
        space,
        ids["owner"],
        ids["thread"],
        json.dumps([{"type": "text", "text": "Written on the .NET server"}]),
    )
    for case, kind in zip(_SECRETS, _KINDS, strict=True):
        await db.execute(
            """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,
            created_by_user_id) VALUES($1,$2,$3,$4,$5,$6)""",
            UUID(case["id"]),
            UUID(case["space"]),
            _EVERYONE,
            kind,
            base64.b64decode(case["cipher"]),
            ids["owner"],
        )
    return ids


class _Folders:
    def __init__(self, root: Path) -> None:
        self.keys = root / "keys"
        self.backup = root / "backup"
        _write_ring(self.keys)
        self.push = self.keys / "web-push-keys"
        self.push.write_text(_PUSH["cipher"], encoding="ascii")
        self.push.chmod(0o600)
        self.vault = Vault([os.urandom(32)])

    def load(self) -> tuple[KeyRing, Vault, Path]:
        return KeyRing.load(self.keys), self.vault, self.push


async def _back_up(db: asyncpg.Connection[Any], folders: _Folders, name: str) -> None:
    """What backup.sh leaves: a folder with checksums, and the database marked backed-up."""
    folder = folders.backup / name
    folder.mkdir(parents=True)
    for file, content in (
        ("database.dump", b"dump"),
        ("MANIFEST", b"database=test\n"),
        ("row-counts.txt", b"public.secrets 4\n"),
    ):
        (folder / file).write_bytes(content)
    (folder / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((folder / file).read_bytes()).hexdigest()}  {file}\n"
            for file in ("MANIFEST", "database.dump", "row-counts.txt")
        )
    )
    from drover.upgrade.state import MARKER_SQL, record

    await db.execute(MARKER_SQL)
    await record(db, "backed-up", name)


async def _ciphertexts(db: asyncpg.Connection[Any]) -> dict[UUID, bytes]:
    rows = await db.fetch("SELECT id, ciphertext FROM secrets")
    return {row["id"]: bytes(row["ciphertext"]) for row in rows}


async def _as_app(db: asyncpg.Connection[Any]) -> asyncpg.Pool[asyncpg.Record]:
    name = str(await db.fetchval("SELECT current_database()"))

    async def connect(*args: object, **kwargs: object) -> asyncpg.Connection[Any]:
        return await connect_test_database(name)

    async def setup(connection: Any) -> None:
        await connection.execute("SET ROLE drover_app")

    return await asyncpg.create_pool(connect=connect, setup=setup, min_size=1, max_size=2)


async def test_the_server_refuses_a_dotnet_database_until_it_is_converted(
    dotnet: asyncpg.Connection[Any], tmp_path: Path
) -> None:
    await _seed(dotnet)
    pool = await _as_app(dotnet)
    try:
        async with pool.acquire() as connection:
            assert await problem(connection) == REFUSAL
        # The one-off database step (this server's migrations) refuses it and changes nothing:
        # the backup must be of the data as the .NET server left it.
        tables = await dotnet.fetchval("SELECT count(*) FROM pg_tables")
        await dotnet.execute("SET ROLE drover_owner")
        with pytest.raises(UpgradeRequired, match="has not been converted yet"):
            await schema.migrate(dotnet)
        await dotnet.execute("RESET ROLE")
        assert await dotnet.fetchval("SELECT to_regclass('sys.dotnet_upgrade')") is None
        assert await dotnet.fetchval("SELECT count(*) FROM pg_tables") == tables
        async with pool.acquire() as connection:
            assert await problem(connection) == REFUSAL
    finally:
        await pool.close()
    # With no verified backup the conversion changes nothing.
    folders = _Folders(tmp_path)
    before = await _ciphertexts(dotnet)
    with pytest.raises(UpgradeRefused, match="no verified backup"):
        await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    assert await _ciphertexts(dotnet) == before


async def test_a_dotnet_database_upgrades_and_the_server_reads_everything(
    dotnet: asyncpg.Connection[Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await _seed(dotnet)
    folders = _Folders(tmp_path)
    original_push = folders.push.read_bytes()
    await _back_up(dotnet, folders, "dotnet-20261219T000000Z")

    result = await upgrade(dotnet, backup_root=folders.backup, load=folders.load)

    assert result == Result("converted", 4, "converted", now=True)
    assert all(value.startswith(b"DHV1") for value in (await _ciphertexts(dotnet)).values())
    assert await dotnet.fetchval("SELECT state FROM sys.dotnet_upgrade") == "converted"
    # The .NET push file is kept beside the converted one, and the key pair is the same.
    assert (folders.keys / "web-push-keys.dotnet").read_bytes() == original_push
    assert folders.push.read_bytes().startswith(b"DHV1")
    assert folders.push.stat().st_mode & 0o077 == 0
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://drover.example.org")
    monkeypatch.setenv("DROVER_VAULT_KEYS_FILE", str(folders.keys / "vault"))
    monkeypatch.delenv("DROVER_PUSH_KEY_FILE", raising=False)
    channel = Channel.load(folders.vault)
    assert channel is not None and channel.public == _PUSH["public"]

    # The database step runs after it, as in compose, and changes nothing of the upgrade.
    await dotnet.execute("SET ROLE drover_owner")
    await schema.migrate(dotnet)
    await dotnet.execute("RESET ROLE")
    assert await dotnet.fetchval("SELECT state FROM sys.dotnet_upgrade") == "converted"

    pool = await _as_app(dotnet)
    try:
        async with pool.acquire() as connection:
            assert await problem(connection) is None
        for case, kind in zip(_SECRETS, _KINDS, strict=True):
            space = UUID(case["space"])
            async with TenantScope(pool, TenantContext(space, ids["owner"])).begin() as work:
                value = await folders.vault.reveal(work, space, UUID(case["id"]), kind)
            assert value == case["plain"]
        space = UUID(_SECRETS[0]["space"])
        async with TenantScope(pool, TenantContext(space, ids["owner"])).begin() as work:
            bot = await work.connection.fetchval("SELECT name FROM bots WHERE id=$1", ids["bot"])
            thread = await work.connection.fetchval(
                "SELECT bot_id FROM threads WHERE id=$1", ids["thread"]
            )
            parts = await work.connection.fetchval(
                "SELECT parts FROM messages WHERE thread_id=$1", ids["thread"]
            )
            email = await work.connection.fetchval(
                "SELECT email FROM users WHERE id=$1", ids["owner"]
            )
        assert (bot, thread, email) == ("Helper", ids["bot"], "owner@upgrade.test")
        assert json.loads(parts)[0]["text"] == "Written on the .NET server"
    finally:
        await pool.close()

    # Running it again does nothing.
    converted = await _ciphertexts(dotnet)
    pushed = folders.push.read_bytes()
    assert await upgrade(dotnet, backup_root=folders.backup, load=folders.load) == Result(
        "converted"
    )
    assert await _ciphertexts(dotnet) == converted
    assert folders.push.read_bytes() == pushed


async def test_a_failure_part_way_leaves_the_dotnet_data_as_it_was(
    dotnet: asyncpg.Connection[Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(dotnet)
    folders = _Folders(tmp_path)
    await _back_up(dotnet, folders, "dotnet-20261219T000000Z")
    before = await _ciphertexts(dotnet)
    original_push = folders.push.read_bytes()

    class Failing(Vault):
        sealed = 0

        def seal(self, *args: Any) -> bytes:
            Failing.sealed += 1
            if Failing.sealed == 3:
                raise OSError("simulated crash")
            return super().seal(*args)

    failing = Failing([os.urandom(32)])
    with pytest.raises(OSError, match="simulated crash"):
        await upgrade(
            dotnet,
            backup_root=folders.backup,
            load=lambda: (KeyRing.load(folders.keys), failing, folders.push),
        )
    assert await _ciphertexts(dotnet) == before
    assert await dotnet.fetchval("SELECT state FROM sys.dotnet_upgrade") == "backed-up"
    assert folders.push.read_bytes() == original_push
    assert not (folders.keys / "web-push-keys.dotnet").exists()

    # A crash after the push key was replaced and before the commit: the next run finishes.
    async def crash(*args: Any, **kwargs: Any) -> None:
        raise OSError("simulated crash at commit")

    monkeypatch.setattr(convert_module, "record", crash)
    with pytest.raises(OSError, match="at commit"):
        await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    assert await _ciphertexts(dotnet) == before
    assert folders.push.read_bytes().startswith(b"DHV1")
    assert (folders.keys / "web-push-keys.dotnet").read_bytes() == original_push
    monkeypatch.undo()

    result = await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    assert result == Result("converted", 4, "kept", now=True)
    assert all(value.startswith(b"DHV1") for value in (await _ciphertexts(dotnet)).values())


async def test_a_backup_that_changed_stops_the_upgrade(
    dotnet: asyncpg.Connection[Any], tmp_path: Path
) -> None:
    await _seed(dotnet)
    folders = _Folders(tmp_path)
    await _back_up(dotnet, folders, "dotnet-20261219T000000Z")
    before = await _ciphertexts(dotnet)
    (folders.backup / "dotnet-20261219T000000Z" / "database.dump").write_bytes(b"other")
    with pytest.raises(UpgradeRefused, match="no longer matches"):
        await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    await dotnet.execute("UPDATE sys.dotnet_upgrade SET backup = 'dotnet-missing'")
    with pytest.raises(UpgradeRefused, match="not on the backup volume"):
        await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    assert await _ciphertexts(dotnet) == before
    assert folders.push.read_text(encoding="ascii") == _PUSH["cipher"]


async def test_the_upgrade_removes_direct_grants_a_bot_issued_and_logs_the_bots(
    dotnet: asyncpg.Connection[Any], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from test_crew_postgres import _seed as crew_seed

    await _seed(dotnet)
    crew = await crew_seed(dotnet)
    await dotnet.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
        granted_by_bot_id,is_direct) VALUES($1,$2,$3,'allow','current',$4,true)""",
        crew.space,
        crew.sibling,
        crew.tool,
        crew.caller,
    )
    kept = await dotnet.fetchval(
        "SELECT count(*) FROM tool_grants WHERE NOT (is_direct AND granted_by_bot_id IS NOT NULL)"
    )
    folders = _Folders(tmp_path)
    await _back_up(dotnet, folders, "dotnet-20261219T000000Z")
    with caplog.at_level(logging.INFO, logger="drover.upgrade"):
        result = await upgrade(dotnet, backup_root=folders.backup, load=folders.load)
    assert (result.state, result.removed_grants) == ("converted", 1)
    assert (
        await dotnet.fetchval(
            "SELECT count(*) FROM tool_grants WHERE is_direct AND granted_by_bot_id IS NOT NULL"
        )
        == 0
    )
    assert await dotnet.fetchval("SELECT count(*) FROM tool_grants") == kept
    assert "Removed 1 direct tool grants issued by a bot" in caplog.text
    assert str(crew.caller) in caplog.text


async def test_a_failed_conversion_keeps_the_direct_grants_a_bot_issued(
    dotnet: asyncpg.Connection[Any], tmp_path: Path
) -> None:
    from test_crew_postgres import _seed as crew_seed

    await _seed(dotnet)
    crew = await crew_seed(dotnet)
    await dotnet.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
        granted_by_bot_id,is_direct) VALUES($1,$2,$3,'allow','current',$4,true)""",
        crew.space,
        crew.sibling,
        crew.tool,
        crew.caller,
    )
    folders = _Folders(tmp_path)
    await _back_up(dotnet, folders, "dotnet-20261219T000000Z")

    def broken() -> tuple[KeyRing, Vault, Path]:
        _, vault, push = folders.load()
        return KeyRing({}), vault, push

    with pytest.raises(UpgradeRefused):
        await upgrade(dotnet, backup_root=folders.backup, load=broken)
    assert (
        await dotnet.fetchval(
            "SELECT count(*) FROM tool_grants WHERE is_direct AND granted_by_bot_id IS NOT NULL"
        )
        == 1
    )
    assert await dotnet.fetchval("SELECT state FROM sys.dotnet_upgrade") == "backed-up"


async def test_a_new_database_is_this_servers_and_needs_no_upgrade(
    database: asyncpg.Connection[Any], tmp_path: Path
) -> None:
    assert await database.fetchval("SELECT state FROM sys.dotnet_upgrade") == "fresh"
    assert await classify(database) is None
    folders = _Folders(tmp_path)
    assert await upgrade(database, backup_root=folders.backup, load=folders.load) == Result("fresh")
    pool = await _as_app(database)
    try:
        async with pool.acquire() as connection:
            assert await problem(connection) is None
    finally:
        await pool.close()


def test_a_push_key_already_converted_is_checked_against_the_dotnet_pair(
    tmp_path: Path,
) -> None:
    folders = _Folders(tmp_path)
    ring = KeyRing.load(folders.keys)
    assert convert_push(folders.push, ring, folders.vault) == "converted"
    assert convert_push(folders.push, ring, folders.vault) == "kept"
    # Under another vault key it does not open: refused, never replaced.
    with pytest.raises(UpgradeRefused, match="does not open"):
        convert_push(folders.push, ring, Vault([os.urandom(32)]))
    # No push key at all is fine: notifications were never on.
    assert convert_push(tmp_path / "missing", ring, folders.vault) == "none"
