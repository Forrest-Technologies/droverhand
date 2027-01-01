"""Offline replay of selected price fields from https://models.dev/api.json (2026-12-31)."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_provider_failures import _Answer, _Script, _server

from drover.providers import model_prices
from drover.providers.transport import SecureTransport


async def test_fetch_public_catalog_without_connection_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = Path(__file__).parents[1] / "fixtures/adapters/model-prices/api.json"
    script = _Script([_Answer(raw=data.read_bytes()), _Answer(status=503)])
    async with _server(script) as origin:

        def local(
            url: str, *, allow_private_network: bool, timeout_seconds: float
        ) -> SecureTransport:
            assert url == "https://models.dev" and not allow_private_network
            return SecureTransport(
                origin, allow_private_network=True, timeout_seconds=timeout_seconds
            )

        monkeypatch.setattr(model_prices, "SecureTransport", local)
        book = await model_prices.fetch()
        with pytest.raises(ValueError, match="unavailable"):
            await model_prices.fetch()
    assert not script.bodies and script.paths == ["/api.json", "/api.json"]
    assert book["anthropic"]["claude-sonnet-4-6"].base == (Decimal(3), Decimal(15), Decimal("0.3"))
    assert book["google"]["gemini-pro-latest"].at(200000)[0] == 2
    assert book["google"]["gemini-pro-latest"].at(200001)[0] == 4
    assert book["github-copilot"]["gpt-6.2-sol"].at(272000)[0] == 2
    assert book["github-copilot"]["gpt-6.2-sol"].at(272001)[0] == 4
    assert book["xai"]["grok-4.20-multi-agent-0309"].base[0] == Decimal("1.25")
    assert "anthropic/claude-sonnet-4.6" in book["openrouter"]
