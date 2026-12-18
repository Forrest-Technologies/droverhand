from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import asyncpg
from cryptography.fernet import Fernet
from test_files_postgres import _client
from test_files_postgres import _seed as seed_space

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.rules import RuleBody, RuleCondition, RuleRuntime, RuleStore, RuleToolHandlers


async def _seed(database: asyncpg.Connection[Any]) -> tuple[UUID, UUID, UUID, UUID]:
    user_id, space_id, connection_id = uuid4(), uuid4(), uuid4()
    parent_id, child_id = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'owner','OWNER','owner@rules.test','OWNER@RULES.TEST',true,$2,$3,false,false,false,0)""",
        user_id,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Rules',$2)",
        space_id,
        f"rules-{space_id.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space_id,
        user_id,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Rules','openai','none','space','test','ready')""",
        connection_id,
        space_id,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Parent','parent','','',$3,'test','none','active',0,$4)""",
        parent_id,
        space_id,
        connection_id,
        user_id,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,parent_bot_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id,created_by_bot_id)
           VALUES($1,$2,$3,'Child','child','','',$4,'test','none','active',1,$5,$3)""",
        child_id,
        space_id,
        parent_id,
        connection_id,
        user_id,
    )
    return user_id, space_id, parent_id, child_id


def _body(name: str, effect: str = "block") -> RuleBody:
    return RuleBody(
        name=name,
        enabled=True,
        checkpoint="before_tool",
        effect=effect,  # type: ignore[arg-type]
        conditions=[RuleCondition(kind="tool_kind", toolKinds=["write"])],
    )


async def test_in_transaction_store_runtime_and_tool_authority(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    user, space, parent, child = await _seed(database)
    store = RuleStore(DEFAULT)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, user)).begin() as work:
        inherited_id = await store.save(
            work, bot_id=parent, body=_body("Parent guard"), actor_user_id=user
        )
        tools = RuleToolHandlers(work, store, parent, user)
        added = await tools.call(
            "rule.add_for_descendant",
            {"bot_id": str(child), "operation": "add", "rule": _body("Child guard").model_dump()},
        )
        rules = await RuleRuntime(DEFAULT).load(work, child)
        decision = await rules.before_tool(
            "mail.send", "write", {"to": "person@example.test"}, tool_calls=1, tokens=10
        )
        assert inherited_id in {rule.id for rule in rules.rules}
        assert UUID(str(added["id"])) in {rule.id for rule in rules.rules}
        assert decision is not None and decision.effect == "block"
        await work.commit()

    managed = UUID(str(added["id"]))
    async with TenantScope(app_pool.raw_pool, TenantContext(space, user)).begin() as work:
        row = await work.connection.fetchrow(
            "SELECT managing_bot_id FROM bot_rules WHERE id=$1", managed
        )
        assert row is not None and row["managing_bot_id"] == parent
        child_tools = RuleToolHandlers(work, store, child, user)
        try:
            await child_tools.call("rule.manage_own", {"operation": "remove", "id": str(managed)})
        except ValueError:
            pass
        else:
            raise AssertionError("A descendant changed its ancestor-managed rule.")


async def test_space_and_bot_rules_through_production_boundary(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await seed_space(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    base = f"/api/spaces/{space}"
    rules = f"{base}/rules"
    bot_rules = f"{base}/bots/{bot}/rules"
    body = _body("Guard").model_dump(mode="json", by_alias=True, exclude_none=True)
    async with (
        await _client(app, tickets, owner) as admin,
        await _client(app, tickets, member) as other,
    ):
        for path in (rules, rules + "/", bot_rules, bot_rules + "/"):
            result = await admin.get(path)
            assert result.status_code == 200 and result.json() == []
        for path in (rules, bot_rules):
            assert (await admin.get(path + "/options")).status_code == 200
            assert (await other.post(path, json=body)).status_code == 403
            created = await admin.post(path + "/", json=body)
            assert created.status_code == 201
            identifier = created.json()["id"]
            location = f"{path}/{identifier}"
            assert created.headers["location"] == location
            assert (await admin.get(path)).json()[0]["id"] == identifier
            updated = await admin.put(location, json={**body, "name": "Changed"})
            assert updated.status_code == 200 and updated.json()["name"] == "Changed"
            trial = await admin.post(
                bot_rules + "/try",
                json={"checkpoint": "before_tool", "tool": "sandbox.run", "json": "{}"},
            )
            assert trial.status_code == 200
            assert trial.json()["effect"] == "block"
            if path == rules:
                toggle = f"{base}/bots/{bot}/space-rules/{identifier}"
                assert (await admin.put(toggle, json={"on": False})).status_code == 200
                assert (await other.put(toggle, json={"on": True})).status_code == 403
            assert (await other.delete(location)).status_code == 403
            assert (await admin.delete(location)).status_code == 204
            assert (await admin.delete(location)).status_code == 404
        sentence = await admin.post(
            bot_rules + "/read-sentence", json={"sentence": "Block sending mail."}
        )
        assert sentence.status_code == 200 and sentence.json()["draft"]
        assert (
            await admin.post(bot_rules + "/try", json={"checkpoint": "before_tool", "json": "{"})
        ).status_code == 400
        assert (
            await admin.post(f"{base}/rule-suggestions/{uuid4()}/answer", json={"answer": "yes"})
        ).status_code == 404
