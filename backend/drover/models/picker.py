"""Model selection and favorites scoped to a space and the requesting principal."""

import json
from decimal import Decimal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.models.catalog import project
from drover.models.connections import _KINDS, uses_sign_in
from drover.policy import Policy
from drover.threads.host import chat_model, follow_choice

_KINDS_BY_ID = {r["kind"]: r["displayName"] for r in _KINDS}
_LEVELS = ["minimal", "low", "medium", "high", "xhigh", "max"]


class Favorite(BaseModel):
    connectionId: UUID
    model: str
    favorite: StrictBool


class ChatsModel(BaseModel):
    """The model of every chat without its own. Neither field set follows the bot defaults."""

    model_config = ConfigDict(extra="forbid")
    modelConnectionId: UUID | None = None
    model: str | None = Field(None, max_length=200)


class NamedModel(BaseModel):
    modelConnectionId: UUID
    model: str
    name: str
    connectionName: str


class ChatsModelState(BaseModel):
    chosen: NamedModel | None
    byDefault: NamedModel | None
    # What a chat without its own model uses now. Null until a model is connected.
    current: NamedModel | None


class Choice(BaseModel):
    connectionId: UUID | None = None
    model: str | None = None
    reasoningEffort: str | None = None
    webSearch: str | None = None


def _fits(row: asyncpg.Record, bot: asyncpg.Record, policy: Policy) -> bool:
    settings = json.loads(bot["settings"])
    limits = json.loads(bot["run_limits"])
    ceiling = policy.values["MaxTokensPerRun"]
    tokens = min(
        int(n)
        for n in (limits.get("max_tokens"), settings.get("max_tokens_per_run"), ceiling, 2147483647)
        if n is not None and n != "No limit"
    )
    if tokens == 2147483647:
        return True
    budget = min(
        policy.limit("MaxDelegationTreeCostCents"),
        settings.get("max_delegation_tree_cost_cents") or 2147483647,
    )
    price = project(row)["price"]
    if not isinstance(price, dict):
        return False
    return (
        max(Decimal(str(price.get(k) or 0)) for k in ("inputPerMillion", "outputPerMillion"))
        * tokens
        <= budget * 10000
    )


async def _list(
    work: TenantWork,
    user: UUID,
    policy: Policy,
    bot: asyncpg.Record | None = None,
    *,
    all_connections: bool = True,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    db = work.connection
    connections = await db.fetch(
        """SELECT c.*,s.status AS signed FROM model_connections c
        LEFT JOIN model_connection_credentials s ON c.id=s.model_connection_id AND s.audience_user_id=$1
        ORDER BY c.name,c.id""",
        user,
    )
    catalog = await db.fetch(
        """SELECT c.*,f.model IS NOT NULL AS starred FROM model_catalog c
        LEFT JOIN model_favorites f ON f.model_connection_id=c.model_connection_id AND c.model=f.model
        AND f.audience_user_id=$1 ORDER BY c.display_name,c.model""",
        user,
    )
    favorites = {
        (r["model_connection_id"], r["model"])
        for r in await db.fetch(
            "SELECT model_connection_id,model FROM model_favorites WHERE audience_user_id=$1", user
        )
    }
    models: list[dict[str, object]] = []
    unavailable: list[dict[str, object]] = []
    groups: dict[UUID, list[asyncpg.Record]] = {}
    for row in catalog:
        groups.setdefault(row["model_connection_id"], []).append(row)
    for c in connections:
        cid = c["id"]
        if bot and not all_connections and cid != bot["bot_connection"]:
            continue
        name = c["name"]
        kind = _KINDS_BY_ID.get(c["kind"], c["kind"])
        needs = uses_sign_in(c) and c["signed"] != "active"
        if not policy.offers(c["kind"]) or c["status"] == "disabled" or needs:
            why = (
                f"Sign in to {name} before using its models."
                if needs
                else f"The model connection {name} is disabled."
            )
            unavailable.append(
                {
                    "connectionId": cid,
                    "name": name,
                    "kindName": kind,
                    "problem": why,
                    "action": "sign-in" if needs else "manage",
                }
            )
            continue
        rows = groups.get(cid, [])
        for entry in rows:
            if (
                entry["state"] != "available"
                or (all_connections and "voice-only" in entry["traits"])
                or (bot and not _fits(entry, bot, policy))
            ):
                continue
            cap = project(entry)["capabilities"]
            if not isinstance(cap, dict):
                raise TypeError("Invalid catalog")
            supported = {e.lower() for e in cap["reasoningEfforts"] if isinstance(e, str)}
            efforts = [v for v in _LEVELS if v in supported]
            models.append(
                {
                    "model": entry["model"],
                    "name": entry["display_name"],
                    "connectionId": cid,
                    "provider": name,
                    "kindName": kind,
                    "reasoningEfforts": efforts,
                    "webSearch": cap["webSearch"],
                    "favorite": entry["starred"],
                }
            )
        default = (c["default_model"] or "").strip()
        if (
            bot is None
            and default
            and not any(r["state"] == "available" or r["model"] == default for r in rows)
        ):
            models.append(
                {
                    "model": default,
                    "name": default,
                    "connectionId": cid,
                    "provider": name,
                    "kindName": kind,
                    "reasoningEfforts": [],
                    "webSearch": False,
                    "favorite": (cid, default) in favorites,
                }
            )
    return models, unavailable


async def _named(
    work: TenantWork, connection: UUID | str | None, model: str | None
) -> NamedModel | None:
    row = await work.connection.fetchrow(
        """SELECT c.id,c.name,m.display_name FROM model_connections c
        LEFT JOIN model_catalog m ON m.model_connection_id=c.id AND m.model=$2
        WHERE c.id::text=$1 AND $2<>''""",
        str(connection) if connection else None,
        model,
    )
    if not row:
        return None
    return NamedModel(
        modelConnectionId=row["id"],
        model=str(model),
        name=row["display_name"] or str(model),
        connectionName=row["name"],
    )


async def _chats_model(work: TenantWork, space: UUID) -> ChatsModelState:
    db = work.connection
    settings = json.loads(await db.fetchval("SELECT settings FROM spaces WHERE id=$1", space))
    saved = [settings.get(key) or {} for key in ("chats", "bot_defaults")]
    chosen, default = [
        await _named(work, item.get("model_connection_id"), item.get("model")) for item in saved
    ]
    host = await db.fetchrow("SELECT model_connection_id,model FROM bots WHERE is_chat_host")
    try:
        # Before the first chat this is what that chat would start with.
        now = tuple(host) if host else await chat_model(work)
    except Problem:
        now = None, None
    return ChatsModelState(chosen=chosen, byDefault=default, current=await _named(work, *now))


def picker_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def access(request: Request, space: UUID) -> UUID:
        user, _ = await auth.require_member(request, space)
        return user.user_id

    @router.get("/models")
    async def models(request: Request, space_id: UUID) -> dict[str, object]:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            listed, unavailable = await _list(work, user, policy)
            return {"models": listed, "unavailable": unavailable}

    @router.get("/chats/model", response_model=ChatsModelState)
    async def chats_model(request: Request, space_id: UUID) -> ChatsModelState:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            return await _chats_model(work, space_id)

    @router.put("/chats/model", response_model=ChatsModelState)
    async def set_chats_model(
        request: Request, space_id: UUID, body: ChatsModel
    ) -> ChatsModelState:
        who, role = await auth.require_member(request, space_id)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        name = (body.model or "").strip()
        if bool(name) != bool(body.modelConnectionId):
            raise Problem(400, "Choose a model connection and a model together, or neither.")
        async with TenantScope(pool.raw_pool, TenantContext(space_id, who.user_id)).begin() as work:
            db = work.connection
            await db.execute("SELECT FROM spaces WHERE id=$1 FOR UPDATE", space_id)
            choice = None
            if name:
                listed, _ = await _list(work, who.user_id, policy)
                if not any(
                    (o["connectionId"], o["model"]) == (body.modelConnectionId, name)
                    for o in listed
                ):
                    raise Problem(400, "That model is not offered by that connection.")
                choice = json.dumps(
                    {"model_connection_id": str(body.modelConnectionId), "model": name}
                )
            await db.execute(
                """UPDATE spaces SET settings=CASE WHEN $2::jsonb IS NULL THEN settings-'chats'
                   ELSE jsonb_set(settings,'{chats}',$2) END WHERE id=$1""",
                space_id,
                choice,
            )
            await follow_choice(work)
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,'space.chats_model_changed','space',$2,$4)""",
                uuid7(),
                space_id,
                who.user_id,
                choice or "{}",
            )
            state = await _chats_model(work, space_id)
            await work.commit()
            return state

    @router.put("/model-favorites", status_code=204)
    async def favorite(request: Request, space_id: UUID, body: Favorite) -> None:
        user = await access(request, space_id)
        name = body.model.strip()
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            if not await db.fetchval(
                "SELECT true FROM model_connections WHERE id=$1 FOR SHARE", body.connectionId
            ):
                raise Problem(404)
            if not name or len(name) > 200:
                raise Problem(
                    400,
                    "Name the model." if not name else "A model's name is at most 200 characters.",
                )
            if body.favorite:
                await db.execute(
                    """INSERT INTO model_favorites(space_id,audience_user_id,model_connection_id,model)
                    VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING""",
                    space_id,
                    user,
                    body.connectionId,
                    name,
                )
            else:
                await db.execute(
                    "DELETE FROM model_favorites WHERE audience_user_id=$1 AND model_connection_id=$2 AND model=$3",
                    user,
                    body.connectionId,
                    name,
                )
            await work.commit()

    async def conversation(
        request: Request, space: UUID, thread: UUID, across: bool, body: Choice | None
    ) -> dict[str, object]:
        user = await access(request, space)
        async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
            db = work.connection
            if body:
                await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR UPDATE", thread)
            bot = await db.fetchrow(
                """SELECT t.*,b.model bot_model,b.model_connection_id bot_connection,b.model_settings,b.run_limits,s.settings
                FROM threads t JOIN bots b ON b.id=t.bot_id JOIN spaces s ON s.id=t.space_id WHERE t.id=$1""",
                thread,
            )
            if not bot:
                raise Problem(404)
            options, missing = await _list(work, user, policy, bot)
            lookup = {(o["connectionId"], o["model"]): o for o in options}
            primary = bot["bot_connection"]
            base = bot["bot_model"]
            chosen, cid, effort, web = (
                bot["model"],
                bot["model_connection_id"] or primary,
                bot["reasoning_effort"],
                bot["web_search"],
            )
            if body:
                cid = body.connectionId or primary
                chosen = (body.model or "").strip() or None
                if not chosen or (chosen == base and cid == primary):
                    chosen, cid = None, primary
                if (
                    cid != primary or (bot["model_connection_id"] or primary) != primary
                ) and await db.fetchval(
                    "SELECT true FROM runs WHERE thread_id=$1 AND status IN ('queued','running','waiting')",
                    thread,
                ):
                    raise Problem(
                        400, "Wait for this reply to finish before changing its model provider."
                    )
                if chosen and ((not across and cid != primary) or (cid, chosen) not in lookup):
                    raise Problem(400, "That model is not offered by that connection.")
                option = lookup.get((cid, chosen or base), {})
                effort = (
                    body.reasoningEffort.strip().lower()
                    if body.reasoningEffort is not None
                    else None
                )
                levels = option.get("reasoningEfforts")
                if effort and (not isinstance(levels, list) or effort not in levels):
                    raise Problem(400, "That reasoning effort is not available.")
                web = body.webSearch
                if web not in {None, "off", "automatic", "on"} or (
                    web in {"automatic", "on"} and not option.get("webSearch")
                ):
                    raise Problem(400, "Web search is unavailable for this model or mode.")
                await db.execute(
                    "UPDATE threads SET model=$2,model_connection_id=$3,reasoning_effort=$4,web_search=$5 WHERE id=$1",
                    thread,
                    chosen,
                    # A personal chat can lose its default provider without its
                    # owner's knowledge. Keep the provider with the override.
                    cid
                    if (chosen and across and body.connectionId)
                    or (bot["bot_id"] == space and (chosen or effort or web))
                    else None,
                    effort,
                    web,
                )
                await work.commit()
            if (cid, chosen) not in lookup:
                chosen = None
            own = json.loads(bot["model_settings"])
            if not across:
                options = [
                    {
                        "model": o["model"],
                        "name": o["name"],
                        "connectionId": None,
                        "provider": None,
                        "reasoningEfforts": None,
                        "webSearch": False,
                        "kindName": None,
                        "favorite": False,
                    }
                    for o in options
                    if o["connectionId"] == primary
                ]
                if chosen and cid != primary:
                    current = lookup[cid, chosen]
                    options = [o for o in options if o["model"] != chosen]
                    if chosen == base:
                        chosen = "connection-" + cid.hex
                        while any(o["model"] == chosen for o in options):
                            chosen = "_" + chosen
                    options.append(
                        {
                            "model": chosen,
                            "name": f"{current['name']} ({current['provider']})",
                            "connectionId": None,
                            "provider": None,
                            "reasoningEfforts": None,
                            "webSearch": False,
                            "kindName": None,
                            "favorite": False,
                        }
                    )
            return {
                "botModel": base,
                "botModelName": lookup.get((primary, base), {}).get("name", base),
                "chosen": chosen,
                "models": options,
                "botModelConnectionId": primary if across else None,
                "chosenConnectionId": cid if across and chosen else None,
                "reasoningEffort": effort if across else None,
                "webSearch": web if across else None,
                "botReasoningEffort": own.get("reasoning_effort") if across else None,
                "botWebSearch": own.get("web_search", "off") if across else "off",
                "unavailable": missing if across else [],
            }

    @router.get("/threads/{thread_id:uuid}/models")
    async def choice(
        request: Request, space_id: UUID, thread_id: UUID, allConnections: bool = False
    ) -> dict[str, object]:
        return await conversation(request, space_id, thread_id, allConnections, None)

    @router.put("/threads/{thread_id:uuid}/model")
    async def choose(
        request: Request,
        space_id: UUID,
        thread_id: UUID,
        body: Choice,
        allConnections: bool = False,
    ) -> dict[str, object]:
        return await conversation(request, space_id, thread_id, allConnections, body)

    return router
