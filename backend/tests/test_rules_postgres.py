from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from test_files_postgres import _client
from test_files_postgres import _seed as seed_space

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.decisions.client import DecisionAnswer
from drover.decisions.service import Decisions
from drover.policy import DEFAULT
from drover.rules import (
    RuleBody,
    RuleCondition,
    RuleRuntime,
    RuleStore,
    RuleSuggestions,
    RuleToolHandlers,
    SuggestionAssessment,
    SuggestionPrompt,
)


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


@pytest.mark.parametrize("for_all_bots", [False, True], ids=["bot", "space"])
async def test_a_rule_keeps_its_place_unless_a_position_is_sent(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, for_all_bots: bool
) -> None:
    owner, _member, space, bot = await seed_space(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    base = f"/api/spaces/{space}"
    path = f"{base}/rules" if for_all_bots else f"{base}/bots/{bot}/rules"
    async with await _client(app, tickets, owner) as admin:
        identifiers: dict[str, str] = {}

        def body(name: str, **changes: object) -> dict[str, object]:
            written = _body(name).model_dump(mode="json", by_alias=True, exclude_none=True)
            return written | changes

        async def create(name: str, **changes: object) -> None:
            created = await admin.post(path, json=body(name, **changes))
            assert created.status_code == 201
            identifiers[name] = created.json()["id"]

        async def change(name: str, **changes: object) -> int:
            changed = await admin.put(f"{path}/{identifiers[name]}", json=body(name, **changes))
            assert changed.status_code == 200
            return int(changed.json()["position"])

        async def order() -> list[str]:
            listed = (await admin.get(path)).json()
            assert [rule["position"] for rule in listed] == list(range(len(listed)))
            return [rule["name"] for rule in listed]

        for name in ("first", "second", "third"):
            await create(name)
        assert await order() == ["first", "second", "third"]

        assert await change("first", enabled=False) == 0
        assert await change("second", effect="ask") == 1
        assert await change("second", position=None) == 1
        assert await order() == ["first", "second", "third"]

        assert await change("third", position=0) == 0
        assert await order() == ["third", "first", "second"]
        assert await change("third", position=99) == 2
        assert await order() == ["first", "second", "third"]

        await create("fourth", position=1)
        assert await order() == ["first", "fourth", "second", "third"]
        await create("fifth")
        assert await order() == ["first", "fourth", "second", "third", "fifth"]


async def test_suggestion_generation_projection_and_answers_stay_private(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await seed_space(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    captured: list[SuggestionPrompt] = []

    async def judge(prompt: SuggestionPrompt) -> SuggestionAssessment:
        captured.append(prompt)
        return SuggestionAssessment(
            standing=0.89 if len(captured) == 1 else 0.99,
            sentence="s2",
            sentence_probability=0.95,
            self_contained=0.95,
            covered=0.01,
            checkpoint="before_tool",
            checkpoint_probability=0.99,
            effect="ask",
            effect_probability=0.99,
            tool_scope="changes",
            tool_scope_probability=0.99,
        )

    base = f"/api/spaces/{space}"
    async with (
        await _client(app, tickets, owner) as admin,
        await _client(app, tickets, member) as other,
    ):
        thread = (await admin.put(f"{base}/bots/{bot}/main-thread")).json()["id"]
        secret = "sk-" + "A" * 24
        sent = await admin.post(
            f"{base}/threads/{thread}/messages",
            json={"text": f"Token {secret} must stay private. Always ask me before sending email."},
        )
        message = UUID(sent.json()["message"]["id"])
        run = UUID(sent.json()["run"]["id"])
        parts = [
            {
                "type": "text",
                "text": f"Token {secret} must stay private. Always ask me before sending email.",
            },
            {
                "type": "tool_result",
                "tool_call_id": str(uuid4()),
                "tool_name": "private.lookup",
                "result": {"value": "private-tool-value"},
            },
        ]
        await database.execute(
            "UPDATE messages SET parts=$2::jsonb WHERE id=$1", message, json.dumps(parts)
        )
        await database.execute(
            "UPDATE threads SET audience_user_id=$2 WHERE id=$1", UUID(thread), UUID(int=0)
        )

        suggestions = RuleSuggestions(app_pool, DEFAULT, None, judge)
        assert await suggestions.screen_run(space, owner.user_id, run) is None
        assert not await database.fetchval("SELECT EXISTS(SELECT 1 FROM rule_suggestions)")
        suggestion = await suggestions.screen_run(space, owner.user_id, run)
        assert suggestion is not None
        assert len(captured) == 2
        assert secret not in captured[0].message
        assert "[redacted]" in captured[0].message
        assert "private-tool-value" not in captured[0].message
        assert captured[0].sentences[1] == "Always ask me before sending email."
        event = await database.fetchrow(
            "SELECT type,data FROM run_events WHERE root_run_id=$1 AND type='rule.suggested'",
            run,
        )
        assert event is not None and event["type"] == "rule.suggested"
        assert str(suggestion) in str(event["data"])

        owner_messages = await admin.get(f"{base}/threads/{thread}/messages")
        member_messages = await other.get(f"{base}/threads/{thread}/messages")
        assert owner_messages.status_code == member_messages.status_code == 200
        assert owner_messages.json()[0]["suggestion"]["id"] == str(suggestion)
        assert member_messages.json()[0]["suggestion"] is None

        answer = f"{base}/rule-suggestions/{suggestion}/answer"
        assert (await other.post(answer, json={"answer": "yes"})).status_code == 404
        declined = await admin.post(answer, json={"answer": "no"})
        assert declined.status_code == 200
        assert declined.json()["status"] == "declined"
        repeated = await admin.post(answer, json={"answer": "no"})
        assert repeated.status_code == 409
        added = await admin.post(answer, json={"answer": "yes", "allBots": True})
        assert added.status_code == 200
        assert added.json()["status"] == "added"
        assert added.json()["allBots"] is True
        rule = await database.fetchrow(
            "SELECT bot_id,conditions FROM bot_rules WHERE id=$1", UUID(added.json()["ruleId"])
        )
        assert rule is not None and rule["bot_id"] is None
        assert "Always ask me before sending email." in str(rule["conditions"])
        audit = await database.fetchrow(
            """SELECT action,target_kind,target_id,data FROM audit_log
                 WHERE target_id=$1 AND action='space_rule.added'""",
            space,
        )
        assert audit is not None and audit["action"] == "space_rule.added"
        assert audit["target_kind"] == "space"
        assert str(suggestion) in str(audit["data"])


async def test_suggestion_records_metered_usage_even_when_not_confident(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, _member, space, bot = await seed_space(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)

    class FakeClient:
        async def ask_metered(
            self,
            _state: dict[str, str],
            _questions: list[dict[str, object]],
            *,
            picture: bytes | None = None,
        ) -> DecisionAnswer:
            assert picture is None
            return DecisionAnswer({"q1": {"type": "noul", "noul": 0.1}}, 31)

    async def snapshot(_self: Decisions) -> tuple[dict[str, object], FakeClient]:
        return (
            {"model": "decision-test", "input_price_per_million": Decimal("2.5")},
            FakeClient(),
        )

    monkeypatch.setattr(Decisions, "snapshot", snapshot)
    base = f"/api/spaces/{space}"
    async with await _client(app, tickets, owner) as admin:
        thread = (await admin.put(f"{base}/bots/{bot}/main-thread")).json()["id"]
        sent = await admin.post(
            f"{base}/threads/{thread}/messages",
            json={"text": "Always ask me before sending email."},
        )
        run = UUID(sent.json()["run"]["id"])

        assert (
            await RuleSuggestions(app_pool, DEFAULT, None).screen_run(space, owner.user_id, run)
            is None
        )

    usage = await database.fetchrow(
        """SELECT * FROM usage_records
             WHERE run_id=$1 AND model='decision-test'""",
        run,
    )
    assert usage is not None
    assert usage["root_run_id"] == run
    assert usage["bot_id"] == bot
    assert usage["model_connection_id"] is None
    assert usage["input_tokens"] == 31
    assert usage["output_tokens"] == usage["cached_tokens"] == 0
    assert usage["cost"] == Decimal("0.0000775")
    assert usage["currency"] == "USD"
    assert usage["principal_user_id"] == owner.user_id
    assert not await database.fetchval("SELECT EXISTS(SELECT 1 FROM rule_suggestions)")
