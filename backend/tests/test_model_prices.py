"""Public rate cache, exact provider matching and recurring historical pricing."""

import asyncio
from decimal import Decimal

import asyncpg
import pytest
from test_run_stream import seed_runs
from test_usage_prices import _client, _history

from drover.agents.events import UsageRecorded
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.data.tenancy import tenant_scope_is_open
from drover.models import price_cache
from drover.models.catalog import select_model
from drover.providers import model_prices
from drover.worker.usage_prices import price_history, update_prices


@pytest.fixture(autouse=True)
def reset_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_prices, "book", {})
    monkeypatch.setattr(price_cache, "version", None)


def _catalog(source: str, name: str, price: int) -> model_prices.Book:
    return model_prices.parse(
        {
            source: {
                "id": source,
                "models": {
                    name: {"id": name, "cost": {"input": price, "output": 10, "cache_read": 0.1}}
                },
            }
        }
    )


def test_exact_origins_and_corrupt_rates() -> None:
    assert model_prices.provider("openai_compatible", "api_key", "https://api.x.ai/v1/") == "xai"
    for address in (
        "https://api.x.ai.example/v1",
        "https://example.com/v1",
        "http://localhost:8000/v1",
        "https://api.x.ai/v1/private",
    ):
        assert model_prices.provider("openai_compatible", "api_key", address) is None
    assert (
        model_prices.provider("openai_compatible", "api_key", "https://api.moonshot.ai/v1")
        == "moonshotai"
    )
    assert model_prices.provider("openai_signin", "api_key", None) is None
    assert model_prices.provider("openrouter_signin", "sign_in", None) == "openrouter"
    assert model_prices.provider("poe_signin", "sign_in", None) == "poe"
    for invalid in (True, -1, "free", None, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            model_prices.parse(
                {
                    "google": {
                        "id": "google",
                        "models": {"a": {"id": "a", "cost": {"input": invalid, "output": 1}}},
                    }
                }
            )


def test_corrupt_rows_and_ambiguous_tiers_are_skipped_individually() -> None:
    tier = {"input": 2, "output": 8, "tier": {"type": "context", "size": 150000}}
    base = {"input": 1, "output": 4}
    costs = {
        "standard": base,
        "placeholder": {"input": 0, "output": 0},
        "duplicate": base | {"tiers": [tier, tier]},
        "invalid": base | {"tiers": [tier | {"output": -1}]},
        "legacy": base | {"context_over_200k": {"input": 3, "output": 7}},
    }
    data = {name: {"id": name, "cost": cost} for name, cost in costs.items()}
    data["mismatch"] = {"id": "standard", "cost": base}
    result = model_prices.parse({"google": {"id": "google", "models": data}})["google"]
    assert set(result) == {"standard", "legacy"}
    assert result["legacy"].at(200000)[0] == 1 and result["legacy"].at(200001)[0] == 3


async def test_public_cache_has_one_writer_and_survives_outages(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def download() -> model_prices.Book:
        nonlocal calls
        assert not tenant_scope_is_open()
        calls += 1
        if calls == 2:
            raise TimeoutError
        return _catalog("google", "gemini", 3)

    monkeypatch.setattr(model_prices, "fetch", download)
    await asyncio.gather(price_cache.refresh(app_pool), price_cache.refresh(app_pool))
    assert calls == 1
    assert model_prices.book == _catalog("google", "gemini", 3)
    scope = TenantScope(app_pool.raw_pool, TenantContext())
    async with scope.begin() as work:
        db = work.connection
        assert await db.fetchval("SELECT count(*) FROM model_price_cache") == 1
        stamp = await db.fetchval(
            "UPDATE model_price_cache SET next_fetch=now() RETURNING changed_at"
        )
        await work.commit()
    model_prices.book = {}
    monkeypatch.setattr(price_cache, "version", None)
    await price_cache.refresh(app_pool)
    assert calls == 2 and model_prices.book == _catalog("google", "gemini", 3)
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT changed_at FROM model_price_cache") == stamp
        await work.connection.execute("UPDATE model_price_cache SET next_fetch=now()")
        await work.commit()
    await price_cache.refresh(app_pool)
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT changed_at FROM model_price_cache") == stamp


async def test_new_rates_revisit_old_spaces_without_repricing_known_costs(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_runs(database)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            "UPDATE model_connections SET kind='gemini' RETURNING *"
        )
        assert row
        await work.connection.execute(
            "UPDATE usage_records SET model='first' WHERE model='gpt-6.2-sol'"
        )
        await work.commit()
    books = iter(
        [
            _catalog("google", "first", 2),
            {
                "google": _catalog("google", "first", 9)["google"]
                | _catalog("google", "unknown", 4)["google"]
            },
        ]
    )

    async def download() -> model_prices.Book:
        return next(books)

    monkeypatch.setattr(model_prices, "fetch", download)
    await update_prices(app_pool)
    pinned = select_model(row, "first", None)
    event = UsageRecorded(250000, 3000, 50000, 0)
    assert pinned.cost(event) == Decimal("0.435")
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT count(cost) FROM usage_records") == 4
        await work.connection.execute("UPDATE model_price_cache SET next_fetch=now()")
        await work.commit()
    await update_prices(app_pool)
    await price_history(app_pool)
    assert pinned.cost(event) == Decimal("0.435")
    assert select_model(row, "first", None).cost(event) == Decimal("1.835")
    async with scope.begin() as work:
        costs = await work.connection.fetch(
            "SELECT cost FROM usage_records WHERE cost IS NOT NULL ORDER BY cost"
        )
        assert [row["cost"] for row in costs] == [
            Decimal(x) for x in ("0.00042", "0.364002", "0.435", "0.435", "0.5")
        ]


def _tiered() -> model_prices.Price:
    return model_prices.Price(
        base=(Decimal(3), Decimal(10), Decimal("0.1")),
        tiers=((250000, (Decimal(4), Decimal(15), Decimal("0.2"))),),
    )


async def test_same_model_on_different_providers_uses_recorded_connection(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_runs(database)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        db = work.connection
        await db.execute("UPDATE model_connections SET kind='anthropic'")
        second = await db.fetchval(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,
            credential_scope,default_model,status,base_url)
            VALUES(gen_random_uuid(),$1,'Secondary','openai_compatible','api_key','space',
                   'shared','ready','https://api.groq.com/openai/v1') RETURNING id""",
            seed.space,
        )
        await db.execute("UPDATE usage_records SET model='shared' WHERE model='gpt-6.2-sol'")
        await db.execute(
            "UPDATE usage_records SET model_connection_id=$1 WHERE input_tokens>250000", second
        )
        await work.commit()

    async def download() -> model_prices.Book:
        return _catalog("anthropic", "shared", 2) | {"groq": {"shared": _tiered()}}

    monkeypatch.setattr(model_prices, "fetch", download)
    await update_prices(app_pool)
    async with scope.begin() as work:
        by_call = await work.connection.fetch(
            "SELECT cost FROM usage_records WHERE cost IS NOT NULL ORDER BY cost"
        )
        assert [r["cost"] for r in by_call] == [
            Decimal(x) for x in ("0.435", "0.435", "0.5", "0.723004")
        ]
        assert await work.connection.fetchval(
            "SELECT (usage->>'cost')::numeric FROM runs"
        ) == Decimal("2.093004")


async def test_override_requeues_unknown_host_and_plan_equivalents_stay_out_of_ledger(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    model_prices.book = {"xai": {"gpt-6.2-sol": _tiered()}}
    async with scope.begin() as work:
        connection = await work.connection.fetchval(
            "UPDATE model_connections SET kind='xai_signin',auth_kind='sign_in' RETURNING id"
        )
        await work.commit()
    async with _client(app_pool, seed) as client:
        result = (await client.get("usage?period=7d&zone=UTC")).json()["usageByModel"]
        assert all(r["cost"] is None for r in result)
        assert sum(Decimal(r["wouldHaveCost"] or 0) for r in result) == Decimal("2.493004")
        async with scope.begin() as work:
            assert await work.connection.fetchval("SELECT count(cost) FROM usage_records") == 1
            await work.connection.execute(
                "UPDATE model_connections SET kind='openai_compatible',auth_kind='api_key',base_url='https://example.com/v1'"
            )
            await work.commit()
        saved = await client.put(
            f"model-connections/{connection}/model-settings",
            json={"model": "unknown", "pricing": {"inputPerMillion": 5, "outputPerMillion": 0}},
        )
        assert saved.status_code == 200
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT usage_pricing_revision FROM spaces") == 1
    await price_history(app_pool)
    async with scope.begin() as work:
        assert await work.connection.fetchval(
            "SELECT cost FROM usage_records WHERE model='unknown'"
        ) == Decimal("0.0005")
        assert await work.connection.fetchval("SELECT count(cost) FROM usage_records") == 2


async def test_old_worker_cannot_commit_outdated_prices(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    await _history(app_pool, seed)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space))
    newer = _catalog("openai", "gpt-6.2-sol", 3)
    async with scope.begin() as work:
        await work.connection.execute(
            "UPDATE model_price_cache SET changed_at=now(), prices=$1::jsonb",
            model_prices.codec.dump_json(newer).decode(),
        )
        await work.commit()
    await price_history(app_pool)
    async with scope.begin() as work:
        assert await work.connection.fetchval("SELECT count(cost) FROM usage_records") == 1
    await price_cache.load(app_pool)
    await price_history(app_pool)
    async with scope.begin() as work:
        assert await work.connection.fetchval(
            "SELECT min(cost) FROM usage_records WHERE input_tokens=250000"
        ) == Decimal("0.635")
