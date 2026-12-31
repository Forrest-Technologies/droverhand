"""Model catalog projections and validated operator overrides."""

import json
from decimal import Decimal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from pydantic.alias_generators import to_camel

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.limits import Selection, TokenRates
from drover.meaning.index import keep_index
from drover.policy import DEFAULT, Policy
from drover.providers import is_openai_address, model_prices, openai_prices
from drover.providers.embeddings import EMBEDDERS, NO_EMBEDDER

_EFFORTS = {"minimal", "low", "medium", "high", "xhigh", "max"}


class Wire(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)


class Abilities(Wire):
    context_tokens: int | None = Field(None, alias="contextSize", strict=True, ge=1, le=2147483647)
    max_output_tokens: int | None = Field(
        None, alias="maxOutputSize", strict=True, ge=1, le=2147483647
    )
    tool_calling: StrictBool | None = None
    vision: StrictBool | None = None
    reasoning: StrictBool | None = None
    reasoning_efforts: list[str] | None = None
    structured_output: StrictBool | None = None
    image_generation: StrictBool | None = None
    embeddings: StrictBool | None = None


class Pricing(Wire):
    input_per_million: Decimal | None = Field(None, ge=0, decimal_places=6, max_digits=28)
    output_per_million: Decimal | None = Field(None, ge=0, decimal_places=6, max_digits=28)
    cached_input_per_million: Decimal | None = Field(None, ge=0, decimal_places=6, max_digits=28)
    currency: str | None = Field(None, pattern="^[a-zA-Z]{3}$")


class Settings(Wire):
    model: str
    capabilities: Abilities | None = None
    pricing: Pricing | None = None


class Vision(Wire):
    model: str
    reads_images: StrictBool = False


class Voice(Wire):
    model: str
    speech_to_text: StrictBool = False
    text_to_speech: StrictBool = False
    realtime_voice: StrictBool = False


def _stored(row: asyncpg.Record, key: str) -> dict[str, object]:
    data: dict[str, object] = json.loads(row[key] or "{}", parse_float=Decimal)
    return {k: v for k, v in data.items() if v is not None}


def _wire(name: str) -> str:
    return {"context_tokens": "contextSize", "max_output_tokens": "maxOutputSize"}.get(
        name, to_camel(name)
    )


def openai_key(connection: asyncpg.Record) -> bool:
    return connection["auth_kind"] == "api_key" and (
        connection["kind"] == "openai"
        or (connection["kind"] == "openai_compatible" and is_openai_address(connection["base_url"]))
    )


def _price(
    raw: dict[str, object],
    prices: dict[str, object],
    rates: openai_prices.Rates | None,
) -> dict[str, object]:
    if rates and str(raw.get("currency", "USD")).upper() == "USD":
        raw = {
            "input_per_million": rates[0],
            "output_per_million": rates[1],
            "cached_input_per_million": rates[2],
        } | raw
    currency = prices.get("currency", raw.get("currency", "USD"))
    if str(currency).upper() != str(raw.get("currency", "USD")).upper():
        raw = {}
    price = {to_camel(k): prices.get(k, raw.get(k)) for k in Pricing.model_fields}
    price["currency"] = currency
    return price


def _reference(connection: asyncpg.Record, model: str) -> model_prices.Price | None:
    source = model_prices.provider(
        connection["kind"], connection["auth_kind"], connection["base_url"]
    )
    return model_prices.lookup(source, model)


def select_model(connection: asyncpg.Record, model: str, entry: asyncpg.Record | None) -> Selection:
    """Pin all rate tiers before inference. The input count is known only after the call."""
    raw = _stored(entry, "pricing") if entry else {}
    prices = _stored(entry, "operator_pricing") if entry else {}
    reference = _reference(connection, model)
    price = _price(raw, prices, reference.base if reference else None)
    tiers = (
        tuple(
            (size, TokenRates.read(_price(raw, prices, rates))) for size, rates in reference.tiers
        )
        if reference
        else ()
    )
    return Selection.create(connection["id"], model, price, tiers=tiers)


def project(row: asyncpg.Record, connection: asyncpg.Record) -> dict[str, object]:
    reference = _reference(connection, row["model"])
    standard = reference.base if reference else None
    operator = _stored(row, "operator_capabilities")
    prices = _stored(row, "operator_pricing")
    actual = _stored(row, "capabilities") | operator
    names = [_wire(k) for k in Abilities.model_fields if k in operator]
    names.extend(_wire(k) for k in Pricing.model_fields if k != "currency" and k in prices)
    fields: dict[str, object] = {
        "context_tokens": None,
        "max_output_tokens": None,
        "tool_calling": True,
        "streaming": True,
        "vision": False,
        "reasoning": False,
        "reasoning_efforts": [],
        "structured_output": False,
        "web_search": False,
        "image_generation": False,
        "embeddings": False,
        "speech_to_text": False,
        "text_to_speech": False,
        "realtime_voice": False,
        "voice_set_by_operator": False,
        "pdf_input": False,
    }
    capabilities = {_wire(k): actual.get(k, v) for k, v in fields.items()}
    capabilities["visionSetByOperator"] = operator.get("vision") is True
    if not capabilities["reasoning"]:
        capabilities["reasoningEfforts"] = []
    return {
        "model": row["model"],
        "displayName": row["display_name"],
        "capabilities": capabilities,
        "price": _price(_stored(row, "pricing"), prices, standard),
        "privacyMode": row["privacy_mode"],
        "traits": row["traits"],
        "state": row["state"],
        "lastSeenAt": row["last_seen_at"],
        "operatorSet": names,
    }


def _settings(body: Settings, entry: asyncpg.Record) -> tuple[dict[str, object], dict[str, object]]:
    abilities = body.capabilities or Abilities.model_validate({})
    changes = abilities.model_dump(exclude_none=True)
    changes.pop("reasoning_efforts", None)
    if abilities.reasoning_efforts:
        efforts = list(dict.fromkeys(e.strip().lower() for e in abilities.reasoning_efforts))
        if not _EFFORTS.issuperset(efforts):
            raise Problem(
                400, "Choose effort levels from minimal, low, medium, high, xhigh and max."
            )
        if not changes.get("reasoning", _stored(entry, "capabilities").get("reasoning")):
            raise Problem(
                400, "Choose effort levels only for a model that thinks before answering."
            )
        changes["reasoning_efforts"] = efforts
    prices = (body.pricing or Pricing.model_validate({})).model_dump(exclude_none=True)
    currency = prices.pop("currency", None)
    if prices:
        prices["currency"] = (
            currency.upper() if currency else _stored(entry, "pricing").get("currency", "USD")
        )
    return changes, prices


def _numbers(values: dict[str, object]) -> str | None:
    # PostgreSQL jsonb retains exact decimals. Never round through floating point here.
    return (
        "{"
        + ",".join(
            json.dumps(k) + ":" + (str(v) if isinstance(v, Decimal) else json.dumps(v))
            for k, v in values.items()
        )
        + "}"
        if values
        else None
    )


def catalog_routes(auth: Authentication, pool: DatabasePool, policy: Policy = DEFAULT) -> APIRouter:
    maximum = policy.limit("MaxModelsPerConnection")
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/model-connections/{connection_id:uuid}")

    @router.get("/models")
    async def models(
        request: Request, space_id: UUID, connection_id: UUID
    ) -> list[dict[str, object]]:
        identity, _ = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            provider = await work.connection.fetchrow(
                "SELECT kind,auth_kind,base_url FROM model_connections WHERE id=$1", connection_id
            )
            if not provider:
                raise Problem(404)
            return [
                project(r, provider)
                for r in await work.connection.fetch(
                    "SELECT * FROM model_catalog WHERE model_connection_id=$1 ORDER BY model",
                    connection_id,
                )
            ]

    async def update(
        request: Request, space: UUID, connection: UUID, body: Settings | Vision | Voice | str
    ) -> dict[str, object]:
        user, role = await auth.require_member(request, space)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        name = (body if isinstance(body, str) else body.model).strip()
        if not name or len(name) > 200:
            raise Problem(400, "Name the model." if not name else "The model name is too long.")
        async with TenantScope(pool.raw_pool, TenantContext(space, user.user_id)).begin() as work:
            db = work.connection
            provider = await db.fetchrow(
                "SELECT kind,auth_kind,base_url FROM model_connections WHERE id=$1 FOR UPDATE",
                connection,
            )
            if not provider:
                raise Problem(404)
            kind = provider["kind"]
            if isinstance(body, (Vision, Voice)) and kind != "openai_compatible":
                raise Problem(400, "This provider reports its own capabilities.")
            entry = await db.fetchrow(
                "SELECT * FROM model_catalog WHERE model_connection_id=$1 AND model=$2 FOR UPDATE",
                connection,
                name,
            )
            if entry is None and isinstance(body, Settings):
                if (
                    await db.fetchval(
                        "SELECT count(*) FROM model_catalog WHERE model_connection_id=$1",
                        connection,
                    )
                    >= maximum
                ):
                    raise Problem(
                        400,
                        f"This connection already holds {maximum} models, the most this server keeps for one connection.",
                    )
                entry = await db.fetchrow(
                    """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,last_seen_at)
                   VALUES($1,$2,$3,$3,'available',now()) RETURNING *""",
                    space,
                    connection,
                    name,
                )
            if not entry:
                raise Problem(404)
            abilities = _stored(entry, "operator_capabilities")
            prices = _stored(entry, "operator_pricing")
            discovered = _stored(entry, "capabilities")
            if isinstance(body, Vision):
                if body.reads_images:
                    abilities["vision"] = True
                else:
                    abilities.pop("vision", None)
            elif isinstance(body, Voice):
                flags = body.model_dump(exclude={"model"})
                discovered.update(flags, voice_set_by_operator=any(flags.values()))
            else:
                abilities, prices = ({}, {}) if isinstance(body, str) else _settings(body, entry)
                if abilities.get("embeddings") and kind not in EMBEDDERS:
                    raise Problem(400, NO_EMBEDDER)
                await db.execute(
                    """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                 VALUES($1,$2,'user',$3,'model.settings_changed','model_connection',$4,
                   jsonb_build_object('model',$5::text,'before',$6::jsonb,'after',$7::jsonb))""",
                    uuid4(),
                    space,
                    user.user_id,
                    connection,
                    name,
                    _numbers(
                        _stored(entry, "operator_capabilities") | _stored(entry, "operator_pricing")
                    ),
                    _numbers(abilities | prices),
                )
            result = await db.fetchrow(
                """UPDATE model_catalog SET operator_capabilities=$3,operator_pricing=$4,
                 capabilities=coalesce($5,'{}'::jsonb) WHERE model_connection_id=$1 AND model=$2 RETURNING *""",
                connection,
                name,
                _numbers(abilities),
                _numbers(prices),
                _numbers(discovered),
            )
            if not result:
                raise Problem(409)
            if prices != _stored(entry, "operator_pricing"):
                await db.execute(
                    """UPDATE spaces SET usage_priced_at=NULL,
                           usage_pricing_revision=usage_pricing_revision+1 WHERE id=$1""",
                    space,
                )
            if isinstance(body, (Settings, str)):
                await keep_index(work, space)
            await work.commit()
            return project(result, provider)

    @router.put("/model-settings")
    async def settings(
        request: Request, space_id: UUID, connection_id: UUID, body: Settings
    ) -> dict[str, object]:
        return await update(request, space_id, connection_id, body)

    @router.delete("/model-settings", status_code=204)
    async def clear(request: Request, space_id: UUID, connection_id: UUID, model: str) -> None:
        await update(request, space_id, connection_id, model)

    @router.put("/models/vision")
    async def vision(
        request: Request, space_id: UUID, connection_id: UUID, body: Vision
    ) -> dict[str, object]:
        return await update(request, space_id, connection_id, body)

    @router.put("/models/voice")
    async def voice(
        request: Request, space_id: UUID, connection_id: UUID, body: Voice
    ) -> dict[str, object]:
        return await update(request, space_id, connection_id, body)

    return router
