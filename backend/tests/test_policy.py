import json
import secrets
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import Policy


@pytest.mark.parametrize("preset", ["self_hosted", "hosted"])
def test_preset_round_trip(preset: str) -> None:
    source = Path(__file__).parents[1] / "drover" / "catalog" / f"{preset}.json"
    reference = json.loads(source.read_bytes())
    overrides = {r["rule"]: r["setting"] for r in reference["rules"]}
    assert len(overrides) == 109
    assert Policy.resolve(preset, overrides, protected_keys=True, terms="1").status() == reference


def test_policy_rejects_looser_settings() -> None:
    for overrides in [
        {"AllowPrivateAddresses": "true"},
        {"MaxModelsPerConnection": "1001"},
        {"MinScheduleIntervalMinutes": "1"},
        {"MaxBotsPerSpace": "0"},
        {"SandboxAdapters": "All"},
        {"KeyRingProtection": "FilePermissions"},
        {"unknown": "false"},
    ]:
        with pytest.raises(ValueError):
            Policy.resolve("hosted", overrides, protected_keys=True, terms="1")
    with pytest.raises(ValueError, match="public addresses"):
        Policy.resolve(overrides={"OpenRegistration": "true"})
    with pytest.raises(ValueError, match="Protected"):
        Policy.load({"DROVER_POLICY": "hosted"})
    with pytest.raises(ValueError):
        Policy.load({"Drover__Policy__Rules__AllowPrivateAddres": "false"})


async def test_registration(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    policy = Policy.load(
        {
            "Drover__Policy__Rules__OpenRegistration": "true",
            "Drover__Policy__Rules__AllowPrivateAddresses": "false",
            "Drover__Policy__Rules__RequireTermsAcceptance": "true",
            "Drover__Policy__TermsVersion": "v2",
        }
    )
    app = create_app(app_pool, Tickets([Fernet.generate_key()]), policy=policy)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        assert (await client.get("/api/register")).status_code == 404
        await Accounts(app_pool).create_first(
            f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(20)
        )
        assert (await client.get("/api/register")).json() == {"termsVersion": "v2"}
        await client.get("/api/antiforgery")
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        body = {
            "email": f"{uuid4()}@example.test",
            "displayName": "User",
            "password": secrets.token_urlsafe(20),
        }
        assert (await client.post("/api/register", headers=headers, json=body)).status_code == 400
        body["acceptedTermsVersion"] = "v2"
        registered = await client.post("/api/register", headers=headers, json=body)
        assert registered.status_code == 201
        assert len(registered.json()["spaces"]) == 1
        assert (await client.get("/api/status")).json() == policy.status()
        assert (
            await database.fetchval(
                "SELECT count(*) FROM users WHERE terms_version='v2' AND terms_accepted_at IS NOT NULL"
            )
            == 1
        )


def test_deployment_override_limits_and_disabled_capabilities() -> None:
    from drover.policy import _ACTIVE, _RULES, DEFAULT

    settings = {
        f"Drover__Policy__Rules__{name}": "No limit"
        if _RULES[name].isLimit
        else DEFAULT.values[name]
        for name in _ACTIVE
    }
    settings.update(
        {
            "Drover__Policy__Rules__AllowLocalScreen": "false",
            "Drover__Policy__Rules__AllowLiveAvatars": "false",
            "Drover__Policy__Rules__AllowWebTools": "false",
            "Drover__Policy__Rules__MaxMemoryNoteCharacters": "37",
        }
    )
    loaded = Policy.load(settings)
    assert not any(
        loaded.enabled(name) for name in ("AllowLocalScreen", "AllowLiveAvatars", "AllowWebTools")
    )
    assert loaded.limit("MaxMemoryNoteCharacters") == 37
    for name in _ACTIVE - {"MaxMemoryNoteCharacters"}:
        if _RULES[name].isLimit:
            assert loaded.limit(name) == 2147483647
    with pytest.raises(ValueError):
        Policy.load({**settings, "drover__policy__rules__allowlocalscreen": "true"})
