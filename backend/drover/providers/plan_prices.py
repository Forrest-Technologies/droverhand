"""API equivalents for personal plans only. Never used for billing or budget checks."""

from decimal import Decimal

from drover.limits import TokenRates
from drover.providers import model_prices

# https://platform.claude.com/docs/en/about-claude/pricing (2026-12-31).
# Cache writes are included in input in the ledger. Their premium cannot be recovered.
_OPUS = TokenRates(Decimal(5), Decimal(25), Decimal("0.50"))
_SONNET = TokenRates(Decimal(2), Decimal(10), Decimal("0.10"))
_CLAUDE = {
    "claude-fable-5-2": TokenRates(Decimal(8), Decimal(40), Decimal("0.20")),
    "claude-opus-5-6": TokenRates(Decimal(4), Decimal(20), Decimal("0.20")),
    "claude-opus-5-5": TokenRates(Decimal(4), Decimal(20), Decimal("0.20")),
    "claude-opus-5": _OPUS,
    "claude-opus-4-8": _OPUS,
    "claude-opus-4-7": _OPUS,
    "claude-opus-4-6": _OPUS,
    "claude-sonnet-5-6": _SONNET,
    "claude-sonnet-5-5": _SONNET,
    "claude-sonnet-5": TokenRates(Decimal(2), Decimal(10), Decimal("0.20")),
    "claude-sonnet-4-6": TokenRates(Decimal(3), Decimal(15), Decimal("0.30")),
}


def equivalent(kind: str, model: str, inputs: int) -> TokenRates | None:
    public = model_prices.equivalent(kind, model)
    if public:
        return TokenRates(*public.at(inputs))
    return _CLAUDE.get(model) if kind == "anthropic_signin" else None
