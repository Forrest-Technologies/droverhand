"""Space defaults and the ordered model chain used to explain fallback choices."""

import json
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.bots.contracts import ModelFallbackBody
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.models.catalog import project
from drover.spaces import require_space


class Fallbacks(BaseModel):
    fallbacks: list[ModelFallbackBody] | None = None


def stored(items: list[ModelFallbackBody]) -> list[dict[str, str]]:
    return [{"connection_id": str(item.connectionId), "model": item.model} for item in items]


def _read(items: list[dict[str, str]] | None) -> list[ModelFallbackBody]:
    return [
        ModelFallbackBody(connectionId=UUID(item["connection_id"]), model=item["model"])
        for item in items or []
    ]


async def _lookup(work: TenantWork, items: list[ModelFallbackBody]) -> list[asyncpg.Record]:
    return await work.connection.fetch(
        """SELECT m.*,c.name AS connection_name,c.status AS connection_status,
        f.cid AS selected_id,f.name AS selected_model
        FROM unnest($1::uuid[],$2::text[]) WITH ORDINALITY AS f(cid,name,position)
        LEFT JOIN model_connections c ON c.id=f.cid
        LEFT JOIN model_catalog m ON m.model_connection_id=c.id AND m.model=f.name
        ORDER BY f.position""",
        [i.connectionId for i in items],
        [i.model for i in items],
    )


async def validate_fallbacks(
    work: TenantWork, items: list[ModelFallbackBody], primary: tuple[UUID, str] | None = None
) -> list[ModelFallbackBody]:
    if len(items) > 5:
        raise Problem(400, "Choose at most 5 fallback models.")
    seen: set[tuple[UUID, str]] = set()
    normalized = []
    for item in items:
        model = item.model.strip()
        key = (item.connectionId, model)
        if not model or len(model.encode("utf-16-le")) > 400:
            raise Problem(400, "Choose a model for every fallback.")
        if key == primary:
            raise Problem(400, "A fallback model cannot repeat the primary model.")
        if key in seen:
            raise Problem(400, "A fallback model can appear only once.")
        seen.add(key)
        normalized.append(ModelFallbackBody(connectionId=item.connectionId, model=model))
    if normalized:
        for row in await _lookup(work, normalized):
            if row["connection_name"] is None:
                raise Problem(400, "Choose fallback connections from this space.")
            if row["model"] is None:
                raise Problem(
                    400, f"The model {row['selected_model']} is not in that connection's catalog."
                )
            if row["state"] == "missing":
                raise Problem(400, f"The model {row['display_name']} is missing from its provider.")
    return normalized


def _mismatches(
    name: str, settings: dict[str, Any], count: int, primary: dict[str, Any], caps: dict[str, Any]
) -> list[str]:
    issues = []
    if count and not caps.get("toolCalling", True):
        issues.append(
            f"Cannot call tools, so {name}'s {count} granted tools are not available on it."
        )
    if primary.get("vision") and not caps.get("vision"):
        issues.append("Cannot read images.")
    if settings.get("structured_output") and not caps.get("structuredOutput"):
        issues.append("Cannot produce the structured output this bot asks for.")
    if settings.get("web_search", "off") != "off" and not caps.get("webSearch"):
        issues.append("Cannot use the built-in web search this bot asks for.")
    wanted, offered = settings.get("max_output_tokens"), caps.get("maxOutputSize")
    if wanted and offered and wanted > offered:
        issues.append(f"Writes at most {offered:,} tokens; {name} asks for up to {wanted:,}.")
    size = caps.get("contextSize")
    if size and size < (primary.get("contextSize") or 0):
        issues.append(f"Holds {size:,} tokens; {name}'s primary model holds more.")
    return issues


async def _chain(work: TenantWork, bot: UUID) -> list[dict[str, object]]:
    row = await work.connection.fetchrow(
        """SELECT b.name,b.model_connection_id,b.model,b.model_settings,
      s.settings,(SELECT count(*) FROM effective_grants(b.id)) AS granted
      FROM bots b JOIN spaces s ON s.id=b.space_id WHERE b.id=$1 AND b.status<>'removed'""",
        bot,
    )
    if row is None:
        raise Problem(404)
    settings = json.loads(row["model_settings"])
    selections = settings.get("fallbacks")
    if not selections and settings.get("use_space_fallbacks", True):
        selections = json.loads(row["settings"]).get("model_fallbacks")
    first = ModelFallbackBody(connectionId=row["model_connection_id"], model=row["model"])
    entries = await _lookup(work, [first, *_read(selections)])
    result = []
    primary: dict[str, Any] = {}
    for index, entry in enumerate(entries):
        projection = project(entry) if entry["model"] else {}
        caps = projection.get("capabilities", {})
        price = projection.get("price", {})
        if not isinstance(caps, dict) or not isinstance(price, dict):
            raise TypeError("Invalid model metadata")
        if index == 0:
            primary = caps
        if entry["connection_name"] is None or entry["state"] == "missing":
            continue
        result.append(
            {
                "connectionId": entry["selected_id"],
                "connectionName": entry["connection_name"],
                "connectionStatus": entry["connection_status"],
                "model": entry["selected_model"],
                "displayName": entry["display_name"] or entry["selected_model"],
                "capabilities": {
                    "tools": caps.get("toolCalling", True),
                    "vision": caps.get("vision", False),
                    "contextTokens": caps.get("contextSize"),
                    "structuredOutput": caps.get("structuredOutput", False),
                },
                "prices": {
                    "input": price.get("inputPerMillion"),
                    "output": price.get("outputPerMillion"),
                    "currency": price.get("currency", "USD"),
                },
                "privacyMode": entry["privacy_mode"],
                "mismatches": _mismatches(row["name"], settings, row["granted"], primary, caps),
            }
        )
    return result


def fallback_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def scope(
        request: Request, space: UUID, *, admin: bool = False
    ) -> tuple[TenantScope, UUID]:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return TenantScope(pool.raw_pool, TenantContext(space, identity.user_id)), identity.user_id

    @router.get("/model-fallbacks")
    async def get(request: Request, space_id: UUID) -> Fallbacks:
        tenant, _ = await scope(request, space_id)
        async with tenant.begin() as work:
            raw = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=$1", space_id
            )
            if raw is None:
                raise Problem(404)
            return Fallbacks(fallbacks=_read(json.loads(raw).get("model_fallbacks")))

    @router.put("/model-fallbacks")
    async def update(request: Request, space_id: UUID, body: Fallbacks) -> Fallbacks:
        tenant, user = await scope(request, space_id, admin=True)
        async with tenant.begin() as work:
            values = await validate_fallbacks(work, body.fallbacks or [])
            raw = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE", space_id
            )
            if raw is None:
                raise Problem(404)
            before = json.loads(raw).get("model_fallbacks", [])
            after = stored(values)
            await work.connection.execute(
                """UPDATE spaces SET settings=jsonb_set(settings,'{model_fallbacks}',$2::jsonb)
                WHERE id=$1""",
                space_id,
                json.dumps(after),
            )
            await work.connection.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,'space.updated','space',$2,$4)""",
                uuid7(),
                space_id,
                user,
                json.dumps(
                    {"before": {"model_fallbacks": before}, "after": {"model_fallbacks": after}}
                ),
            )
            await work.commit()
        return Fallbacks(fallbacks=values)

    @router.get("/bots/{bot_id:uuid}/model-chain")
    async def chain(
        request: Request, space_id: UUID, bot_id: UUID
    ) -> dict[str, list[dict[str, object]]]:
        tenant, _ = await scope(request, space_id)
        async with tenant.begin() as work:
            return {"models": await _chain(work, bot_id)}

    return router
