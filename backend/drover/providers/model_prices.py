"""Public USD token rates. The only outbound request is for the entire public catalog."""

import asyncio
import json
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, TypeAdapter

from drover.catalog.kinds import KINDS
from drover.providers import is_openai_address, openai_prices
from drover.providers.openai_prices import Rates
from drover.providers.transport import SecureTransport

# Never infer a provider from a model name or accept a host supplied by the catalog.
_API = {"openai": "openai", "anthropic": "anthropic", "gemini": "google", "venice": "venice"}
_METERED = {"openrouter_signin": "openrouter", "poe_signin": "poe"}
_PLANS = {
    "openai_signin": "openai",
    "anthropic_signin": "anthropic",
    "copilot_signin": "github-copilot",
    "xai_signin": "xai",
}
_ALIASES = {
    "fireworks": "fireworks-ai",
    "moonshot": "moonshotai",
    "novita": "novita-ai",
    "together": "togetherai",
}


def _compatible_endpoints() -> dict[str, str]:
    addresses = {
        "https://api.anthropic.com/v1": "anthropic",
        "https://generativelanguage.googleapis.com/v1beta/openai": "google",
        "https://api.venice.ai/api/v1": "venice",
        "https://api.deepseek.com/v1": "deepseek",
        "https://api.together.xyz/v1": "togetherai",
        "https://api.perplexity.ai": "perplexity",
    }
    endpoints = next(k["namedProviders"] for k in KINDS if k["kind"] == "openai_compatible")
    if not isinstance(endpoints, list):
        raise TypeError("Invalid compatible provider list")
    for endpoint in endpoints:
        address = endpoint["address"].rstrip("/")
        name = endpoint["id"]
        # Skip local servers, account-specific URLs and the separate coding plan.
        if endpoint["local"] or "{blank}" in address or name == "zai-coding":
            continue
        if address.startswith("https://"):
            addresses[address] = _ALIASES.get(name, name)
    return addresses


_COMPATIBLE = _compatible_endpoints()
_PROVIDERS = (
    set(_API.values()) | set(_METERED.values()) | set(_PLANS.values()) | set(_COMPATIBLE.values())
)


class Price(BaseModel, frozen=True):
    base: Rates
    tiers: tuple[tuple[int, Rates], ...] = ()

    def at(self, inputs: int) -> Rates:
        for threshold, rates in reversed(self.tiers):
            if inputs > threshold:
                return rates
        return self.base


type Book = dict[str, dict[str, Price]]
codec: TypeAdapter[Book] = TypeAdapter(dict[str, dict[str, Price]])
book: Book = {}


def provider(kind: str, auth: str, address: str | None) -> str | None:
    if kind in _METERED:
        return _METERED[kind]
    if auth != "api_key":
        return None
    if kind == "openai_compatible":
        if is_openai_address(address):
            return "openai"
        return _COMPATIBLE.get((address or "").rstrip("/"))
    return _API.get(kind)


def lookup(source: str | None, model: str) -> Price | None:
    if not source:
        return None
    found = book.get(source, {}).get(model)
    if found or source != "openai":
        return found
    base, long = openai_prices.standard(model)
    if not base:
        return None
    return Price(base=base, tiers=((openai_prices.LONG_AFTER, long),) if long else ())


def equivalent(kind: str, model: str) -> Price | None:
    return lookup(_PLANS.get(kind), model)


def thresholds() -> list[int]:
    # Split subscription aggregates only where the per-call price can change.
    return sorted(
        {openai_prices.LONG_AFTER}
        | {
            size
            for source in _PLANS.values()
            for price in book.get(source, {}).values()
            for size, _ in price.tiers
        }
    )


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise TypeError
    amount = Decimal(str(value))
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or not 0 <= amount <= 1_000_000 or not -12 <= exponent <= 12:
        raise ValueError
    return amount


def _rates(raw: object) -> Rates:
    if not isinstance(raw, dict):
        raise TypeError
    return (
        _amount(raw.get("input")),
        _amount(raw.get("output")),
        _amount(raw["cache_read"]) if "cache_read" in raw else None,
    )


def _price(cost: dict[str, object]) -> Price:
    base = _rates(cost)
    # All-zero entries in public catalogs can be placeholders. Explicit provider
    # and operator zero prices are still authoritative.
    if not any(base):
        raise ValueError
    tiers = []
    raw = cost.get("tiers", [])
    if not isinstance(raw, list):
        raise TypeError
    for step in raw:
        if not isinstance(step, dict):
            raise TypeError
        tier = step.get("tier")
        if not isinstance(tier, dict) or tier.get("type") != "context":
            raise ValueError
        size = tier.get("size")
        if type(size) is not int or not 0 < size <= 2147483647:
            raise ValueError
        tiers.append((size, _rates(step)))
    if not tiers and "context_over_200k" in cost:
        tiers.append((200000, _rates(cost["context_over_200k"])))
    if any(not any(rates) for _, rates in tiers) or len({size for size, _ in tiers}) != len(tiers):
        raise ValueError
    return Price(base=base, tiers=tuple(sorted(tiers)))


def parse(payload: object) -> Book:
    result: Book = {}
    if not isinstance(payload, dict):
        raise TypeError("Invalid price catalog")
    for source in sorted(_PROVIDERS):
        data = payload.get(source)
        if not isinstance(data, dict) or data.get("id") != source:
            continue
        models = data.get("models")
        if not isinstance(models, dict):
            continue
        for name, model in models.items():
            if (
                not isinstance(name, str)
                or not name
                or len(name) > 256
                or not name.isprintable()
                or not isinstance(model, dict)
                or model.get("id") != name
            ):
                continue
            cost = model.get("cost")
            if not isinstance(cost, dict):
                continue
            try:
                price = _price(cost)
            except (TypeError, ValueError):
                continue
            result.setdefault(source, {})[name] = price
    if not result:
        raise ValueError("Empty price catalog")
    return result


def _decode(raw: bytearray) -> Book:
    try:
        return parse(json.loads(raw, parse_float=Decimal))
    except InvalidOperation as error:
        raise ValueError("Invalid price in catalog") from error


async def fetch() -> Book:
    async with (
        SecureTransport(
            "https://models.dev", allow_private_network=False, timeout_seconds=25
        ) as client,
        client.stream("GET", "/api.json") as response,
    ):
        if response.status != 200:
            raise ValueError("Price catalog unavailable")
        raw = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            raw.extend(chunk)
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError("Price catalog too large")
    return await asyncio.to_thread(_decode, raw)
