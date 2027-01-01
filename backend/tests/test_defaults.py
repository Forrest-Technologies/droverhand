import json
import secrets
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool


async def test_stale_defaults(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    tickets = Tickets([Fernet.generate_key()])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    cid = uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
          VALUES ($1,$2,'Model','openai_compatible','none','space','ready')""",
        cid,
        space,
    )
    path = f"/api/spaces/{space}/bot-defaults"
    bots = f"/api/spaces/{space}/bots"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"Authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        original = (await client.get(path)).json()["defaults"]
        defaults = original | {
            "model": "local",
            "modelConnectionId": str(cid),
            "memoryEnabled": True,
        }
        assert (await client.put(path, json={"defaults": defaults})).status_code == 200
        one = await client.post(bots, json={"name": "One", "modelConnectionId": str(UUID(int=0))})
        assert one.status_code == 201
        locked = defaults | {"memoryEnabled": False, "memoryChangeable": False}
        preview = (await client.post(path + "/preview", json=locked)).json()
        assert len(preview["changes"]) == 1
        assert (
            await client.post(bots, json={"name": "Two", "modelConnectionId": str(UUID(int=0))})
        ).status_code == 201
        stale = await client.put(
            path, json={"defaults": locked, "fingerprint": preview["fingerprint"]}
        )
        assert stale.status_code == 409 and len(stale.json()["changes"]) == 2
        assert (
            await database.fetchval(
                "SELECT count(*) FROM bots WHERE memory_settings->>'enabled'='true'"
            )
            == 2
        )
        saved = await client.put(
            path, json={"defaults": locked, "fingerprint": stale.json()["fingerprint"]}
        )
        assert saved.status_code == 200
        assert (
            await database.fetchval(
                "SELECT count(*) FROM bots WHERE memory_settings->>'enabled'='true'"
            )
            == 0
        )
        assert (await client.put(path, json={"defaults": defaults})).status_code == 200
        change = (await client.get(path + "/apply/memory")).json()
        assert len(change["changes"]) == 2
        payload = {"setting": "memory", "fingerprint": change["fingerprint"]}
        assert (await client.post(path + "/apply", json=payload)).json() == change["changes"]
        assert (await client.post(path + "/apply", json=payload)).status_code == 409

        await database.execute("UPDATE model_connections SET default_model='local'")
        file = {
            "version": 1,
            "name": "Portable",
            "description": "purpose",
            "instructions": "hello\u202eworld",
            "suggestedModel": "local",
        }
        assert (
            await client.post(bots + "/import", json={"file": json.dumps(file | {"grants": []})})
        ).status_code == 400
        contents = {"file": json.dumps(file)}
        view = (await client.post(bots + "/import/preview", json=contents)).json()
        assert view["hiddenCharacters"] == 1 and view["instructions"] == "hello[U+202E]world"
        imported = await client.post(bots + "/import", json=contents)
        assert imported.status_code == 201 and imported.json()["status"] == "paused"
        assert (await client.get(imported.headers["location"] + "/export")).json() == file


def test_space_settings_keep_numeric_sandbox_enums_separate_from_wire_names() -> None:
    from drover.bots.defaults import Defaults

    for mode, name in enumerate(("none", "private", "subtree")):
        for number, network in ((0, "off"), (2, "open")):
            legacy = {"sandbox_policy": mode, "sandbox_network": number}
            defaults = Defaults.from_storage(json.dumps(legacy))
            assert defaults.sandboxPolicy == name
            assert defaults.sandboxNetwork == network
            persisted = json.loads(defaults.stored())
            assert persisted["sandbox_policy"] == mode
            assert persisted["sandbox_network"] == number
            assert (
                Defaults.from_storage(
                    json.dumps({"sandbox_policy": name, "sandbox_network": network})
                )
                == defaults
            )


@pytest.mark.parametrize("change", ["ceiling", "apply", "edit"])
async def test_turning_off_the_desktop_preserves_the_screen_reader(
    database: asyncpg.Connection, app_pool: DatabasePool, change: str
) -> None:
    from test_run_shaping_postgres import _world

    async with _world(database, app_pool) as world:
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1", UUID(world.bot)
        )
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
                 capabilities,state,last_seen_at)
               VALUES($1,$2,'eye','Eye','{"vision":true}','available',now())""",
            world.space,
            connection,
        )
        path = f"{world.prefix}/bot-defaults"
        definition = f"{world.prefix}/bots/{world.bot}/definition"
        reader = {"modelConnectionId": str(connection), "model": "eye"}
        saved = await world.client.put(
            definition,
            json={
                "sandboxPolicy": "private",
                "sandboxSettings": {"desktop": True, "screenReader": reader},
            },
        )
        assert saved.is_success, saved.text
        assert (await world.client.get(definition)).json()["sandboxSettings"][
            "screenReader"
        ] == reader

        if change == "ceiling":
            defaults = (await world.client.get(path)).json()["defaults"] | {
                "sandboxChangeable": False,
            }
            plan = (await world.client.post(path + "/preview", json=defaults)).json()
            assert len(plan["changes"]) == 1
            disabled = await world.client.put(
                path, json={"defaults": defaults, "fingerprint": plan["fingerprint"]}
            )
        elif change == "apply":
            plan = (await world.client.get(path + "/apply/sandbox")).json()
            assert len(plan["changes"]) == 1
            disabled = await world.client.post(
                path + "/apply", json={"setting": "sandbox", "fingerprint": plan["fingerprint"]}
            )
        else:
            disabled = await world.client.put(
                definition, json={"sandboxPolicy": "none", "sandboxSettings": {"desktop": False}}
            )
        assert disabled.is_success, disabled.text
        bot = (await world.client.get(definition)).json()
        assert bot["sandboxPolicy"] == "none"
        assert not bot["sandboxSettings"]["desktop"]
        assert bot["sandboxSettings"]["screenReader"] == reader

        cleared = await world.client.put(
            definition, json={"sandboxSettings": {"screenReader": None}}
        )
        assert cleared.is_success, cleared.text
        assert (await world.client.get(definition)).json()["sandboxSettings"][
            "screenReader"
        ] is None
