"""Standard USD token prices from https://developers.openai.com/api/docs/pricing (2026-12-31).

Exact API model IDs only. Each triple is input, output and cache reads per million.
The second triple applies to the whole request above 272,000 input tokens.
"""

from decimal import Decimal

LONG_AFTER = 272_000

type Rates = tuple[Decimal, Decimal, Decimal | None]


def _rates(read: str, write: str, cached: str | None = None) -> Rates:
    return Decimal(read), Decimal(write), Decimal(cached) if cached else None


_ASTRA = _rates("8", "40", "0.40"), _rates("16", "60", "0.80")
_SOL = _rates("2", "10", "0.10"), _rates("4", "15", "0.20")
_PRO = _rates("30", "180"), _rates("60", "270")
_STANDARD: dict[str, tuple[Rates, Rates | None]] = {
    "gpt-6.3-astra": _ASTRA,
    "gpt-6.3-astra-healthcare": _ASTRA,
    "gpt-6.3-astra-law": _ASTRA,
    "gpt-6.2-astra": _ASTRA,
    "gpt-6.2-astra-healthcare": _ASTRA,
    "gpt-6.2-sol": _SOL,
    "gpt-6.1-sol": _SOL,
    "gpt-6.1-terra": (_rates("1", "5", "0.05"), _rates("2", "7.50", "0.10")),
    "gpt-6-astra": (_rates("10", "50", "1"), _rates("20", "75", "2")),
    "gpt-6-sol": (_rates("2", "10", "0.2"), _rates("4", "15", "0.4")),
    "gpt-6-luna": (_rates("0.10", "0.50", "0.01"), _rates("0.20", "0.75", "0.02")),
    "gpt-6.2-cyber": (_rates("40", "200", "2"), _rates("80", "300", "4")),
    "gpt-6-cyber": (_rates("20", "100", "2"), _rates("40", "150", "4")),
    "gpt-6-rosalind": (_rates("10", "50", "1"), _rates("20", "75", "2")),
    "gpt-5.6-sol": (_rates("5", "30", "0.50"), _rates("10", "45", "1")),
    "gpt-5.6-terra": (_rates("2", "12", "0.20"), _rates("4", "18", "0.40")),
    "gpt-5.6-luna": (_rates("0.20", "1.20", "0.02"), _rates("0.40", "1.80", "0.04")),
    "gpt-5.5": (_rates("5", "30", "0.50"), _rates("10", "45", "1")),
    "gpt-5.5-pro": _PRO,
    "gpt-5.4": (_rates("2.50", "15", "0.25"), _rates("5", "22.50", "0.50")),
    "gpt-5.4-pro": _PRO,
    "gpt-5.4-mini": (_rates("0.75", "4.50", "0.075"), None),
    "gpt-5.4-nano": (_rates("0.20", "1.25", "0.02"), None),
    "gpt-5.2": (_rates("1.75", "14", "0.175"), None),
    "gpt-5.2-pro": (_rates("21", "168"), None),
    "gpt-5.1": (_rates("1.25", "10", "0.125"), None),
    "gpt-4.1": (_rates("2", "8", "0.50"), None),
    "gpt-4.1-mini": (_rates("0.40", "1.60", "0.10"), None),
    "gpt-4o": (_rates("2.50", "10", "1.25"), None),
    "gpt-4o-mini": (_rates("0.15", "0.60", "0.075"), None),
}


def standard(model: str) -> tuple[Rates | None, Rates | None]:
    return _STANDARD.get(model, (None, None))
