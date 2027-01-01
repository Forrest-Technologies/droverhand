"""Provider window normalization and audience-protected run snapshots."""

import json
import secrets
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import asyncpg
import pytest
from stored_replies import stores_replies
from test_provider_failures import _Answer, _ask, _Script, _server
from test_run_stream import Timers, seed_runs
from test_usage_prices import _client

from drover.agents.events import AgentEvent, RunFinished, TextDelta
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.providers.fixed import OpenAIResponsesClient
from drover.providers.quotas import Quotas
from drover.providers.transport import JsonResponse, SecureTransport
from drover.signins.protocols import OAuthTokens
from drover.signins.runner import _Stream
from drover.signins.service import ModelSignIns, _Attempt, load_signed_in_provider
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.ledger import Claim


def test_numeric_windows_only_and_no_invented_resets() -> None:
    now = datetime.now(UTC)
    api = Quotas(uuid4(), "openai")
    api.headers(
        {
            "x-ratelimit-limit-requests": "60",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "1m2.25s",
            "x-ratelimit-limit-tokens": "2",
            "x-ratelimit-remaining-tokens": "3",
            "x-ratelimit-remaining-project-tokens": "NaN",
        },
        now,
    )
    assert api.windows["Requests"]["remainingPercent"] == 0
    assert api.windows["Requests"]["resetsAt"] == (now + timedelta(seconds=62.25)).isoformat()
    assert len(api.windows) == 1
    plan = Quotas(uuid4(), "openai_signin")
    plan.headers(
        {
            "x-codex-primary-used-percent": "12.5",
            "x-codex-primary-window-minutes": "300",
            "x-codex-secondary-used-percent": "50",
            "x-codex-secondary-window-minutes": "10080",
            "x-codex-secondary-reset-at": "1893456000",
        },
        now,
    )
    assert plan.windows["5-hour"]["remainingPercent"] == 87.5
    assert plan.windows["5-hour"]["resetsAt"] is None
    assert plan.windows["Weekly"]["resetsAt"] == "2030-01-01T00:00:00+00:00"
    claude = Quotas(uuid4(), "anthropic_signin")
    stream = _Stream("model", {}, claude)
    assert (
        stream.read(
            b'{"type":"rate_limit_event","rate_limit_info":{"resetsAt":99999999999999999999}}'
        )
        == []
    )
    assert not claude.windows
    stream.read(
        json.dumps(
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "rateLimitType": "seven_day",
                    "utilization": 0.25,
                    "resetsAt": 1893456000,
                },
            }
        ).encode()
    )
    assert claude.windows["Weekly"]["remainingPercent"] == 75
    copilot = Quotas(uuid4(), "copilot_signin")
    copilot.headers(
        {
            "x-usage-ratelimit-session": "rem=99&rst=2030-01-01T00:00:00Z",
            "x-quota-snapshot-chat": "rem=50&ent=-1",
            "x-usage-ratelimit-weekly": "rem=invalid",
            "x-quota-snapshot-premium_interactions": "rem=40&rst=oops",
        },
        now,
    )
    assert list(copilot.windows) == ["Session", "Premium"]
    assert copilot.windows["Premium"]["resetsAt"] is None
    assert copilot.windows["Session"]["remainingPercent"] == 99
    grok = Quotas(uuid4(), "xai_signin")
    grok.grok({"config": {"monthlyLimit": {"val": 400}, "used": {"val": 100}}})
    assert grok.windows["Plan credits"]["remainingPercent"] == 75


async def test_shared_throughput_and_rotated_key(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, 2)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    vault = Vault([secrets.token_bytes(32)])
    async with scope.begin() as work:
        key = await vault.store(work, seed.space, seed.user, "model_key", secrets.token_urlsafe())
        connection = await work.connection.fetchval(
            "UPDATE model_connections SET auth_kind='api_key',secret_id=$1 RETURNING id", key
        )
        await work.commit()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        claim.calls.quotas = Quotas(connection, "openai", key, "scripted")
        claim.calls.quotas.headers(
            {"x-ratelimit-limit-tokens": "40", "x-ratelimit-remaining-tokens": "10"},
            datetime.now(UTC),
        )
        yield TextDelta("Recorded.", None)
        yield RunFinished("completed")

    runner = Runner(app_pool, stores_replies(execute), sleep=Timers().sleep)
    async with _client(app_pool, seed) as client:
        assert await runner.run_one()
        (row,) = (await client.get("usage/limits")).json()
        assert row["model"] == "scripted" and row["windows"][0]["remainingPercent"] == 25
        async with scope.begin() as work:
            new = await vault.store(
                work, seed.space, seed.user, "model_key", secrets.token_urlsafe()
            )
            await work.connection.execute(
                "UPDATE model_connections SET secret_id=$1,quota_windows=NULL", new
            )
            await work.commit()
        assert await runner.run_one()
        assert (await client.get("usage/limits")).json()[0]["windows"] == []
        successor = await seed_runs(database, 0)
        async with scope.begin() as work:
            await work.connection.execute(
                "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
                uuid4(),
                seed.space,
                successor.user,
            )
            updated = await work.connection.execute(
                "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
                seed.space,
                seed.user,
            )
            assert updated == "UPDATE 1"
            await work.commit()
        assert (await client.get("usage/limits")).json() == []


async def test_personal_quota_stays_with_login(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_runs(database, 3)
    viewer = await seed_runs(database, 0)
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        await work.connection.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')",
            uuid4(),
            seed.space,
            viewer.user,
        )
        await work.commit()
    vault = Vault([secrets.token_bytes(32)])
    service = ModelSignIns(app_pool, vault, DEFAULT)
    attempt = _Attempt(
        attempt_id=uuid4(),
        space_id=seed.space,
        user_id=seed.user,
        kind="copilot_signin",
        address="",
        redirect_uri=None,
        wait="poll",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        state="",
        nonce="",
        verifier="",
    )
    connection = await service._store(attempt, OAuthTokens(secrets.token_urlsafe()))
    reading = Quotas(connection, "copilot_signin")
    async with await load_signed_in_provider(
        app_pool, vault, DEFAULT, seed.space, seed.user, connection, "scripted", quotas=reading
    ):
        reading.headers({"x-usage-ratelimit-weekly": "rem=87"}, datetime.now(UTC))

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        claim.calls.quotas = reading
        yield TextDelta("Recorded.", None)
        yield RunFinished("completed")

    runner = Runner(app_pool, stores_replies(execute), sleep=Timers().sleep)
    async with _client(app_pool, seed) as client:
        assert await runner.run_one()
        (row,) = (await client.get("usage/limits")).json()
        assert row["personal"] and row["windows"][0]["remainingPercent"] == 87
        async with _client(app_pool, replace(seed, user=viewer.user)) as other:
            assert (await other.get("usage/limits")).json() == []
        await service._store(attempt, OAuthTokens(secrets.token_urlsafe()))
        assert await runner.run_one()
        assert (await client.get("usage/limits")).json()[0]["windows"] == []
    # A new reply under the replacement login supplies a weekly reading.
    reading = Quotas(connection, "copilot_signin")
    async with await load_signed_in_provider(
        app_pool, vault, DEFAULT, seed.space, seed.user, connection, "scripted", quotas=reading
    ):
        reading.headers(
            {"x-usage-ratelimit-weekly": "rem=81"}, datetime.now(UTC) - timedelta(minutes=10)
        )
    assert await runner.run_one()
    value = secrets.token_urlsafe()
    await service._store(replace(attempt, kind="xai_signin"), OAuthTokens(value))
    profile = uuid4().hex
    account_id = uuid4().hex
    runner_secret = secrets.token_urlsafe(38)
    monkeypatch.setenv("DROVER_CLAUDE_RUNNER_URL", "http://runner.test")
    monkeypatch.setenv("DROVER_CLAUDE_RUNNER_SECRET", runner_secret)
    await service._store(
        replace(attempt, kind="anthropic_signin"),
        OAuthTokens(secrets.token_urlsafe(), details={"profile": profile}),
    )
    await service._store(
        replace(attempt, kind="openai_signin"),
        OAuthTokens(secrets.token_urlsafe(), details={"flow": "code", "account_id": account_id}),
    )
    calls: list[str] = []
    replace_during_request = False

    async def reply(
        self: SecureTransport, method: str, path: str, **kwargs: object
    ) -> JsonResponse:
        assert method == "GET" and "body" not in kwargs
        url = self.url(path)
        headers = kwargs["headers"]
        assert isinstance(headers, dict)
        calls.append(path)
        if path == "/wham/usage":
            assert url == "https://chatgpt.com/backend-api/wham/usage"
            assert headers["chatgpt-account-id"] == account_id
            return JsonResponse(
                200,
                {
                    "rate_limit": {
                        "primary_window": {
                            "used_percent": 23,
                            "limit_window_seconds": 18000,
                            "reset_at": 1893456000,
                        }
                    }
                },
            )
        if path == "/copilot_internal/user":
            if replace_during_request:
                await service._store(attempt, OAuthTokens(secrets.token_urlsafe()))
                raise TimeoutError
            assert url == "https://api.github.com/copilot_internal/user"
            if calls.count(path) > 1:
                return JsonResponse(403, {})
            return JsonResponse(
                200,
                {
                    "quota_snapshots": {
                        "premium_interactions": {"percent_remaining": 31.5},
                        "chat": {"unlimited": True, "percent_remaining": 100},
                    },
                    "quota_reset_date": "2030-01-01T00:00:00Z",
                },
            )
        if path == f"/v1/profiles/{profile}/usage":
            assert url == f"http://runner.test/v1/profiles/{profile}/usage"
            assert headers["Authorization"] == f"Bearer {runner_secret}"
            return JsonResponse(200, {"seven_day": {"usedPercent": 40, "resetsAt": None}})
        assert url == "https://cli-chat-proxy.grok.com/v1/billing?format=credits"
        if calls.count(path) > 1:
            raise TimeoutError
        return JsonResponse(
            200,
            {
                "config": {
                    "creditUsagePercent": 30,
                    "currentPeriod": {
                        "type": "USAGE_PERIOD_TYPE_WEEKLY",
                        "end": "2030-01-01T00:00:00Z",
                    },
                }
            },
        )

    monkeypatch.setattr(SecureTransport, "request_json", reply)
    async with _client(app_pool, replace(seed, user=viewer.user), vault) as other:
        assert (await other.get("usage/limits")).json() == []
        assert not calls
    async with _client(app_pool, seed, vault) as client:
        assert (await client.get("usage?period=7d&zone=UTC")).status_code == 200
        assert not calls
        response = await client.get("usage/limits")
        assert value not in response.text
        assert (
            len(calls) == 4 and runner_secret not in response.text and profile not in response.text
        )
        rows = {row["provider"]: row for row in response.json()}
        copilot, credits = rows["GitHub Copilot"], rows["Grok plan"]
        assert all(row["refresh"] == "live" for row in rows.values() if row != copilot)
        assert copilot["refresh"] == "partial"
        assert copilot["windows"][1] == reading.windows["Weekly"]
        assert rows["Claude plan"]["windows"][0]["remainingPercent"] == 60
        primary = rows["ChatGPT plan"]["windows"][0]
        assert primary["label"] == "5-hour" and primary["remainingPercent"] == 77
        assert len(copilot["windows"]) == 2
        assert copilot["windows"][0]["remainingPercent"] == 31.5
        assert copilot["windows"][0]["resetsAt"] == primary["resetsAt"]
        assert credits["provider"] == "Grok plan"
        assert credits["windows"][0]["remainingPercent"] == 70
        assert credits["windows"][0]["label"] == "Weekly credits"
        assert credits["windows"][0]["resetsAt"] == "2030-01-01T00:00:00+00:00"
        fallback = (await client.get("usage/limits")).json()
        by_name = {row["provider"]: row for row in fallback}
        assert by_name["GitHub Copilot"] == dict(copilot, refresh="unavailable")
        assert by_name["Grok plan"] == dict(credits, refresh="unavailable")
        assert by_name["ChatGPT plan"]["refresh"] == "live"
        assert calls.count("/wham/usage") == 2
        # A bot run can report a newer snapshot before the manual request finishes.
        async with scope.begin() as work:
            await work.connection.execute(
                """UPDATE model_connection_credentials SET quota_windows=jsonb_set(
                    quota_windows,'{checkedAt}',to_jsonb('2099-01-01T00:00:00+00:00'::text))
                    WHERE model_connection_id IN (SELECT id FROM model_connections WHERE kind='openai_signin')"""
            )
            await work.commit()
        replace_during_request = True
        raced = {row["provider"]: row for row in (await client.get("usage/limits")).json()}
        assert raced["ChatGPT plan"]["windows"] == by_name["ChatGPT plan"]["windows"]
        assert raced["GitHub Copilot"]["windows"] == []
        assert calls.count("/wham/usage") == 3
        replace_during_request = False
        await service._store(
            replace(attempt, kind="openai_signin"),
            OAuthTokens(secrets.token_urlsafe(), details={"flow": "browser"}),
        )
        again = (await client.get("usage/limits")).json()
        browser = next(item for item in again if item["provider"] == "ChatGPT plan")
        assert browser["refresh"] == "runs" and browser["windows"] == []
        assert calls.count("/wham/usage") == 3


async def test_plan_stream_updates_usage_without_changing_the_reply() -> None:
    reading = Quotas(uuid4(), "openai_signin")
    answer = _Answer(
        headers={"X-Codex-Primary-Window-Minutes": "300", "X-Codex-Primary-Used-Percent": "24"},
        events=[
            {
                "type": "codex.rate_limits",
                "rate_limits": {
                    "secondary": {
                        "used_percent": 5,
                        "window_minutes": 10080,
                        "reset_at": 1893456000,
                    }
                },
            },
            {"type": "response.output_text.delta", "delta": "ok"},
            {"type": "response.completed", "response": {}},
        ],
    )
    async with _server(_Script([answer])) as origin:
        transport = SecureTransport(origin, allow_private_network=True, quotas=reading)
        async with OpenAIResponsesClient(
            transport, "model-test", secrets.token_urlsafe(), plan="code"
        ) as client:
            assert await _ask(client, stream=True) == "ok"
    assert reading.windows["5-hour"]["remainingPercent"] == 76
    assert reading.windows["Weekly"]["remainingPercent"] == 95
