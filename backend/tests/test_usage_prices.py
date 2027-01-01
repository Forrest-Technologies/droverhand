"""OpenAI token pricing through the catalog, call meter and historical usage reports."""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from stored_replies import stores_replies
from test_run_stream import Seed, Timers, seed_runs

from drover.accounts.credentials import Identity
from drover.agents.events import AgentEvent, RunFinished, TextDelta, UsageRecorded
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.models.catalog import catalog_routes, select_model
from drover.runs.usage import usage_routes
from drover.vault import Vault
from drover.worker import usage_prices
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.meter import MeteredUsage

_SOL = "gpt-6.2-sol"


def _client(pool: DatabasePool, seed: Seed, vault: Vault | None = None) -> httpx.AsyncClient:
    auth = FixedAuthentication(Identity(seed.user, uuid4(), "stamp"), pool)
    app = FastAPI()
    app.include_router(catalog_routes(auth, pool))
    app.include_router(usage_routes(auth, pool, vault))
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"https://localhost/api/spaces/{seed.space}/",
    )


async def test_catalog_defaults_and_overrides_across_context_boundary(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        provider = await work.connection.fetchrow(
            "UPDATE model_connections SET auth_kind='api_key' RETURNING *"
        )
        assert provider
        await work.commit()
    item = f"model-connections/{provider['id']}"
    settings = item + "/model-settings"
    async with _client(app_pool, seed) as client:
        saved = await client.put(settings, json={"model": _SOL})
        assert saved.status_code == 200
        entry = saved.json()
        assert entry["price"] == {
            "inputPerMillion": "2",
            "outputPerMillion": "10",
            "cachedInputPerMillion": "0.10",
            "currency": "USD",
        }
        assert entry["operatorSet"] == []
        assert (await client.get(item + "/models")).json() == [entry]
        short = UsageRecorded(272000, 1000, 100000, 0)
        long = UsageRecorded(272001, 1000, 100000, 0)
        # An explicit model can run before discovery has stored its first row.
        selected = select_model(provider, _SOL, None)
        assert selected.cost(short) == Decimal("0.364")
        assert selected.cost(long) == Decimal("0.723004")
        assert selected.cost(UsageRecorded(0, 0, 0, 0)) is None
        for model in ("gpt-6.3-astra", "gpt-6.3-astra-healthcare"):
            assert select_model(provider, model, None).cost(long) == Decimal("2.892016")
        assert select_model(provider, _SOL + "-unknown", None).cost(short) is None
        assert select_model(provider, "gpt-4o", None).cost(long) == Decimal("0.5650025")
        changed = await client.put(
            settings,
            json={"model": _SOL, "pricing": {"inputPerMillion": 1, "cachedInputPerMillion": 0}},
        )
        assert changed.json()["price"]["outputPerMillion"] == "10"
        async with scope.begin() as work:
            row = await work.connection.fetchrow("SELECT * FROM model_catalog")
            assert row
            custom = select_model(provider, _SOL, row)
            assert custom.cost(long) == Decimal("0.187001")
            assert custom.cost(short) == Decimal("0.182")
        changed = await client.put(
            settings, json={"model": _SOL, "pricing": {"inputPerMillion": 1, "currency": "EUR"}}
        )
        assert changed.json()["price"] == {
            "currency": "EUR",
            "inputPerMillion": 1,
            "outputPerMillion": None,
            "cachedInputPerMillion": None,
        }
        assert (await client.delete(settings, params={"model": _SOL})).status_code == 204
        assert (await client.get(item + "/models")).json() == [entry]


@pytest.mark.parametrize(
    ("kind", "auth"),
    [
        ("openai_compatible", "api_key"),
        ("openai_signin", "api_key"),
        ("openai", "sign_in"),
        ("openai", "none"),
    ],
)
async def test_matching_model_name_does_not_price_other_connections(
    database: asyncpg.Connection, app_pool: DatabasePool, kind: str, auth: str
) -> None:
    seed = await seed_runs(database)
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space)).begin() as work:
        provider = await work.connection.fetchrow(
            """UPDATE model_connections SET kind=$1,auth_kind=$2,
                base_url='https://api.openai.com.example/v1' RETURNING *""",
            kind,
            auth,
        )
        assert provider
        assert select_model(provider, _SOL, None).cost(UsageRecorded(300000, 1, 0, 0)) is None


async def _history(pool: DatabasePool, seed: Seed) -> None:
    async with TenantScope(pool.raw_pool, TenantContext(seed.space)).begin() as work:
        db = work.connection
        await db.execute("UPDATE model_connections SET auth_kind='api_key'")
        await db.execute(
            'UPDATE runs SET usage=\'{"cost":0.5,"input_tokens":500000}\',subtree_usage=\'{"cost":0.5}\''
        )
        await db.execute(
            """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,
                   model,input_tokens,output_tokens,cached_tokens,cost,currency)
               SELECT gen_random_uuid(),space_id,$1,$1,$2,id,m,inputs,outputs,cached,cost,'USD'
               FROM model_connections CROSS JOIN (VALUES
               ('gpt-6.2-sol',250000,3000,50000,NULL::numeric),
               ('gpt-6.2-sol',250000,3000,50000,NULL),
               ('gpt-6.2-sol',272001,1000,100000,NULL),
               ('gpt-6.2-sol',1,1,0,0.5),
               ('gpt-6.2-sol',0,0,0,NULL),
               ('unknown',100,2,0,NULL)) AS v(m,inputs,outputs,cached,cost)""",
            seed.runs[0],
            seed.bot,
        )
        await work.commit()


async def test_upgrade_prices_per_call_once_and_preserves_other_spaces(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usage_prices, "_BATCH", 2)
    seed = await seed_runs(database)
    other = await seed_runs(database)
    await _history(app_pool, seed)
    await _history(app_pool, other)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    async with scope.begin() as work:
        await work.connection.execute("UPDATE spaces SET usage_priced_at=NULL")
        await work.commit()
    await asyncio.gather(usage_prices.price_history(app_pool), usage_prices.price_history(app_pool))
    await usage_prices.price_space(app_pool, seed.space)
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT usage_priced_at IS NOT NULL FROM spaces")
        row = await work.connection.fetchrow(
            """SELECT (usage->>'cost')::numeric,(subtree_usage->>'cost')::numeric,usage->>'input_tokens' FROM runs"""
        )
        assert row and tuple(row) == (Decimal("2.093004"), Decimal("2.093004"), "500000")
        assert (
            await work.connection.fetchval("SELECT count(*) FROM usage_records WHERE cost IS NULL")
            == 2
        )
    async with _client(app_pool, seed) as client:
        usage = (await client.get("usage?period=7d&zone=UTC")).json()["crew"][0]["own"]
        assert Decimal(usage["cost"]) == Decimal("2.093004") and usage["leavesOutUnpriced"]
        detail = (await client.get(f"runs/{seed.runs[0]}/usage")).json()
        assert detail["own"] == usage
    async with TenantScope(app_pool.raw_pool, TenantContext(other.space)).begin() as work:
        assert (
            await work.connection.fetchval("SELECT count(*) FROM usage_records WHERE cost IS NULL")
            == 5
        )


async def test_official_endpoint_prices_new_calls_before_discovery(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    async with scope.begin() as work:
        connection = await work.connection.fetchrow(
            """UPDATE model_connections SET kind='openai_compatible',auth_kind='api_key',
               base_url='https://api.openai.com/v1/' RETURNING *"""
        )
        assert connection
        selected = select_model(connection, _SOL, None)
        await work.commit()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        assert claim.bot == seed.bot
        yield TextDelta("Recorded.", None)
        yield MeteredUsage(272001, 1000, 100000, 0, selected)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=Timers().sleep).run_one()
    async with _client(app_pool, seed) as client:
        detail = (await client.get(f"runs/{seed.runs[0]}/usage")).json()
        assert Decimal(detail["own"]["cost"]) == Decimal("0.723004")
        assert not detail["own"]["leavesOutUnpriced"]
        report = (await client.get("usage?period=7d&zone=UTC")).json()
        (row,) = report["usageByModel"]
        assert row["provider"] == "OpenAI"
        assert row["cost"] == detail["own"]["cost"] and row["wouldHaveCost"] is None
        assert row["cachedTokens"] == 100000 and row["unpricedCalls"] == 0


async def test_upgrade_rolls_up_child_override_without_mixing_currencies(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, count=2)
    child, parent = seed.runs
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    async with scope.begin() as work:
        db = work.connection
        connection = await db.fetchval("SELECT id FROM model_connections")
        await db.execute(
            "UPDATE runs SET parent_run_id=$1,root_run_id=$1,depth=1 WHERE id=$2", parent, child
        )
        await db.execute("UPDATE usage_records SET root_run_id=$1", parent)
        await db.execute("UPDATE usage_records SET currency='EUR' WHERE input_tokens>272000")
        await work.commit()
    async with _client(app_pool, seed) as client:
        response = await client.put(
            f"model-connections/{connection}/model-settings",
            json={"model": _SOL, "pricing": {"inputPerMillion": 0}},
        )
        assert response.status_code == 200
    await usage_prices.price_space(app_pool, seed.space)
    async with scope.begin() as work:
        rows = await work.connection.fetch(
            """SELECT (usage->>'cost')::numeric,(subtree_usage->>'cost')::numeric
               FROM runs ORDER BY depth"""
        )
        assert [tuple(row) for row in rows] == [
            (Decimal("0.5"), Decimal("0.57")),
            (Decimal("0.57"), Decimal("0.57")),
        ]
        assert await work.connection.fetchval(
            "SELECT cost IS NULL FROM usage_records WHERE currency='EUR'"
        )


async def test_report_separates_plan_comparisons_by_request_tier_and_preserves_spend(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    async with scope.begin() as work:
        await work.connection.execute(
            "UPDATE model_connections SET kind='openai_signin',auth_kind='sign_in'"
        )
        await work.commit()
    async with _client(app_pool, seed) as client:
        report = (await client.get("usage?period=7d&zone=UTC")).json()
        rows = report["usageByModel"]
        assert all(
            r["included"] and r["cost"] is None and r["provider"] == "ChatGPT plan" for r in rows
        )
        assert sum(Decimal(r["wouldHaveCost"] or 0) for r in rows) == Decimal("2.093004")
        assert sum(r["cachedTokens"] for r in rows) == 200000
        assert sum(r["unpricedCalls"] for r in rows) == 2
        assert sum(r["calls"] for r in rows) == 6
        assert Decimal(report["crew"][0]["own"]["cost"]) == Decimal("0.5")
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT count(cost) FROM usage_records") == 1


async def test_report_respects_viewer_and_plan_kind(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    successor = await seed_runs(database, 0)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    async with scope.begin() as work:
        db = work.connection
        await db.execute("UPDATE model_connections SET kind='anthropic_signin',auth_kind='sign_in'")
        await db.execute(
            "UPDATE usage_records SET model='claude-sonnet-4-6' WHERE input_tokens=250000"
        )
        await db.execute(
            "UPDATE usage_records SET run_id=NULL,root_run_id=NULL,model='private' WHERE input_tokens<>250000"
        )
        await db.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
            uuid4(),
            seed.space,
            successor.user,
        )
        updated = await db.execute(
            "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
            seed.space,
            seed.user,
        )
        assert updated == "UPDATE 1"
        await work.commit()
    async with _client(app_pool, seed) as client:
        url = "usage?period=7d&zone=UTC"
        rows = (await client.get(url)).json()["usageByModel"]
        assert len(rows) == 1 and rows[0]["calls"] == 2
        assert Decimal(rows[0]["wouldHaveCost"]) == Decimal("1.32")
        async with scope.begin() as work:
            await work.connection.execute("UPDATE model_connections SET kind='openrouter_signin'")
            await work.commit()
        row = (await client.get(url)).json()["usageByModel"][0]
        assert not row["included"] and row["wouldHaveCost"] is None and row["unpricedCalls"] == 2
