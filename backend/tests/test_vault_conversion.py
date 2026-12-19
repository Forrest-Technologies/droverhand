"""Exercise the offline adapter with a generated ring and disposable database."""

import asyncio
import os
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest

from cutover.vault import convert, keyring
from drover.vault import Vault


async def test_offline_conversion(database: asyncpg.Connection, tmp_path: Path) -> None:
    framework = os.getenv("DROVER_REHEARSAL_FRAMEWORK")
    if not framework:
        pytest.skip("The separate source keyring rehearsal requires ASP.NET Core and pwsh")
    ring = tmp_path / "keys"
    ring.mkdir(mode=0o700)
    space, user = uuid4(), uuid4()
    ids = sorted([uuid4(), uuid4()])
    value = os.urandom(24).hex().encode()
    async with keyring(Path(framework), ring, create_test_key=True) as generator:
        first = await generator.transform(space, ids[0], value, protect=True)
        second = await generator.transform(space, ids[1], value, protect=True)
    await database.execute(
        "CREATE TEMP TABLE secrets(id uuid PRIMARY KEY,space_id uuid,audience_user_id uuid,kind text,ciphertext bytea)"
    )
    await database.executemany(
        "INSERT INTO secrets VALUES($1,$2,$3,'model_key',$4)",
        [(ids[0], space, user, first), (ids[1], space, user, first)],
    )
    key = os.urandom(32)
    vault = Vault([key])
    with pytest.raises(asyncio.IncompleteReadError):
        async with keyring(Path(framework), ring) as source:
            await convert(database, source, vault, reverse=False, apply=True)
    assert await database.fetchval("SELECT count(*) FROM secrets WHERE ciphertext=$1", first) == 2
    await database.execute("UPDATE secrets SET ciphertext=$1 WHERE id=$2", second, ids[1])
    async with keyring(Path(framework), ring) as source:
        assert await convert(database, source, vault, reverse=False, apply=False) == 2
        assert (
            await database.fetchval("SELECT ciphertext FROM secrets WHERE id=$1", ids[0]) == first
        )
        assert await convert(database, source, vault, reverse=False, apply=True) == 2
        data = await database.fetchval("SELECT ciphertext FROM secrets WHERE id=$1", ids[0])
        rotated = Vault([os.urandom(32), key])
        assert rotated.open(space, ids[0], user, "model_key", data).encode() == value
        with pytest.raises(ValueError):
            rotated.open(space, ids[0], UUID(int=0), "model_key", data)
        assert await convert(database, source, rotated, reverse=True, apply=True) == 2
        restored = await database.fetchval("SELECT ciphertext FROM secrets WHERE id=$1", ids[0])
        assert await source.transform(space, ids[0], restored, protect=False) == value


async def test_web_push_continuity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from cryptography.hazmat.primitives.asymmetric import ec

    from cutover.push import publish, rewrap
    from drover.push.channel import Channel, encode

    framework = os.getenv("DROVER_REHEARSAL_FRAMEWORK")
    if not framework:
        pytest.skip("Separate source keyring rehearsal")
    ring = tmp_path / "keys"
    ring.mkdir(mode=0o700)
    signing = ec.generate_private_key(ec.SECP256R1())
    old = Channel(signing, "https://example.invalid")
    private = encode(signing.private_numbers().private_value.to_bytes(32, "big"))
    payload = json.dumps({"PrivateKey": private, "PublicKey": old.public}).encode()
    keys = tmp_path / "vault"
    keys.write_text(encode(os.urandom(32)) + "=", encoding="ascii")
    keys.chmod(0o600)
    monkeypatch.setenv("DROVER_VAULT_KEYS_FILE", str(keys))
    async with keyring(Path(framework), ring, create_test_key=True) as source:
        encrypted = await source.transform(
            UUID(int=0), UUID(int=0), payload, protect=True, push=True
        )
        sealed = await rewrap(source, Vault.load(), encode(encrypted))
    target = tmp_path / "push"
    publish(target, sealed)
    with pytest.raises(FileExistsError):
        publish(target, sealed)
    monkeypatch.setenv("DROVER_PUSH_KEY_FILE", str(target))
    monkeypatch.setenv("DROVER_PUBLIC_URL", old.subject)
    current = Channel.load()
    assert current and current.public == old.public
    assert private.encode() not in target.read_bytes()
