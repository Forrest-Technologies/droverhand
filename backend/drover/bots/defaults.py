"""Preview and apply bot defaults atomically under the same tree lock as bot edits."""

import hashlib
import json
from collections.abc import Callable
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request, Response
from pydantic import Field
from starlette.responses import JSONResponse

from drover.accounts.routes import Authentication
from drover.bots.contracts import BotVoiceBody, WireModel, WireUuid
from drover.bots.service import Bots, _api_json, _stored
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import Limits
from drover.policy import Policy
from drover.threads.host import follow_choice

_POLICIES = ("none", "private", "subtree", "named")
_NETWORKS = ("off", "allowlist", "open")
_SETTINGS = {"model", "voice", "memory", "sandbox", "limits"}
_LIMITS = ("maxSteps", "maxTokens", "maxDelegations")


class Defaults(WireModel):
    modelConnectionId: WireUuid | None = None
    model: str | None = Field(None, max_length=200)
    memoryEnabled: bool = False
    memoryChangeable: bool = True
    voice: BotVoiceBody | None = None
    sandboxPolicy: Literal["none", "private", "subtree"] = "none"
    sandboxNetwork: Literal["off", "open"] = "off"
    sandboxDesktop: bool = False
    sandboxChangeable: bool = True
    maxSteps: int | None = Field(None, ge=1, le=2147483647)
    maxTokens: int | None = Field(None, ge=1, le=2147483647)
    maxDelegations: int | None = Field(None, ge=0, le=2147483647)
    limitsChangeable: bool = True

    @classmethod
    def from_storage(cls, raw: str | None) -> "Defaults":
        # SpaceMapping persists numeric enums. Bot columns and HTTP use names.
        values = _api_json(raw, {})
        for key, choices in (("sandboxPolicy", _POLICIES), ("sandboxNetwork", _NETWORKS)):
            value = values.get(key)
            if type(value) is int and 0 <= value < len(choices):
                values[key] = choices[value]
        return cls.model_validate(values, strict=False, extra="ignore")

    def stored(self) -> str:
        values = self.model_dump(mode="json")
        values["sandboxPolicy"] = _POLICIES.index(self.sandboxPolicy)
        values["sandboxNetwork"] = _NETWORKS.index(self.sandboxNetwork)
        return _stored(values)

    def sandbox(self, mode: str, network: str, desktop: bool) -> tuple[str, str, bool]:
        if not self.sandboxChangeable:
            mode = min(mode, self.sandboxPolicy, key=_POLICIES.index)
            network = min(network, self.sandboxNetwork, key=_NETWORKS.index)
            desktop = desktop and self.sandboxDesktop
        return (mode, network, desktop) if mode != "none" else ("none", "off", False)


class Save(WireModel):
    defaults: Defaults
    fingerprint: str | None = None


class Apply(WireModel):
    setting: str
    fingerprint: str


async def validate(work: TenantWork, defaults: Defaults, settings: str, policy: Policy) -> None:
    defaults.model = (defaults.model or "").strip() or None
    if not defaults.model or not defaults.modelConnectionId:
        defaults.modelConnectionId = None
        defaults.model = None
    ids = set()
    if defaults.modelConnectionId:
        ids.add(defaults.modelConnectionId)
    if defaults.voice:
        if not defaults.voice.live and not defaults.voice.speak:
            defaults.voice = None
        else:
            for choice in (defaults.voice.live, defaults.voice.speak):
                if choice:
                    if not choice.model.strip() or len(choice.model) > 200:
                        raise Problem(400, "Choose a voice model.")
                    ids.add(choice.connectionId)
    if ids and await work.connection.fetchval(
        "SELECT count(*) FROM model_connections WHERE id=ANY($1::uuid[])", list(ids)
    ) != len(ids):
        raise Problem(400, "Choose a model connection of this space.")
    if defaults.sandboxPolicy == "none":
        defaults.sandboxDesktop = False
        defaults.sandboxNetwork = "off"
    if defaults.sandboxDesktop and not policy.enabled("AllowDesktopSandboxes"):
        raise Problem(400, "Desktop sandboxes are disabled.")
    if defaults.sandboxNetwork == "open" and not policy.enabled("AllowOpenSandboxNetwork"):
        raise Problem(400, "Open networking is disabled.")
    ceiling = Limits.resolve(policy, json.dumps(json.loads(settings) | {"bot_defaults": {}}))
    if any(
        value is not None and value > limit
        for value, limit in (
            (defaults.maxSteps, ceiling.steps),
            (defaults.maxTokens, ceiling.tokens),
            (defaults.maxDelegations, ceiling.delegations),
        )
    ):
        raise Problem(400, "Choose limits within the space's run limits.")


def _sandbox(mode: str, network: str, desktop: bool) -> str:
    if mode == "none":
        return "No sandbox"
    who = {
        "private": "Own sandbox",
        "subtree": "Sandbox shared with other sharing bots in this branch",
        "named": "Sandbox shared with named bots",
    }[mode]
    reach = {"off": "no network", "open": "open internet", "allowlist": "named hosts"}[network]
    return f"{who}, {reach}" + (", with a screen" if desktop else "")


def _voice(voice: BotVoiceBody | None) -> str:
    parts = []
    if voice:
        for slot, label in [(voice.speak, "reads aloud with"), (voice.live, "calls with")]:
            if slot:
                parts.append(f"{label} {slot.model}" + (f" ({slot.voice})" if slot.voice else ""))
    text = ", ".join(parts) or "The space's voice"
    return text[0].upper() + text[1:]


def _limits(values: dict[str, object]) -> str:
    parts = []
    for key, label in zip(_LIMITS, ("model call", "token", "handoff"), strict=True):
        value = values.get(key)
        if isinstance(value, int):
            parts.append(f"{value:,} {label}" + ("s" if key == "maxTokens" or value != 1 else ""))
    return ", ".join(parts) or "The space's limits"


def _change(
    row: asyncpg.Record, d: Defaults, setting: str, names: dict[UUID, str]
) -> tuple[dict[str, str], dict[str, object]] | None:
    now: list[str] = []
    after: list[str] = []
    patch: dict[str, object] = {}
    if (
        setting == "model"
        and d.modelConnectionId
        and (d.modelConnectionId, d.model) != (row["model_connection_id"], row["model"])
    ):
        now.append(f"{row['model']} on {names[row['model_connection_id']]}")
        after.append(f"{d.model} on {names[d.modelConnectionId]}")
        patch.update(connection=d.modelConnectionId, model=d.model)
    if setting in {"memory", "lock"}:
        memory = _api_json(row["memory_settings"], {"enabled": False})
        active = bool(memory["enabled"])
        target = (
            d.memoryEnabled
            if setting == "memory"
            else active and (d.memoryChangeable or d.memoryEnabled)
        )
        if target != active:
            now.append("Remembers people" if active else "Remembers nothing")
            after.append("Remembers people" if target else "Remembers nothing")
            patch["memory"] = _stored(memory | {"enabled": target})
    if setting in {"sandbox", "lock"}:
        options = _api_json(row["sandbox_settings"], {"network": "off", "desktop": False})
        old = (
            (str(row["sandbox_policy"]), str(options["network"]), bool(options["desktop"]))
            if row["sandbox_policy"] != "none"
            else ("none", "off", False)
        )
        new = (
            (d.sandboxPolicy, d.sandboxNetwork, d.sandboxDesktop)
            if setting == "sandbox"
            else d.sandbox(*old)
        )
        if old != new:
            now.append(_sandbox(*old))
            after.append(_sandbox(*new))
            mode, network, desktop = new
            options.update(network=network, desktop=desktop)
            if not desktop:
                options["screenReader"] = None
            patch.update(mode=mode, sandbox=_stored(options))
    if setting == "voice":
        voice = (
            BotVoiceBody.model_validate(_api_json(row["voice"], {}), strict=False, extra="ignore")
            if row["voice"]
            else None
        )
        if voice != d.voice:
            now.append(_voice(voice))
            after.append(_voice(d.voice))
            patch["voice"] = _stored(d.voice.model_dump(mode="json")) if d.voice else None
    if setting == "limits":
        values = _api_json(row["run_limits"], {})
        updated = d.model_dump(include=set(_LIMITS))
        if any(updated[k] != values.get(k) for k in _LIMITS):
            now.append(_limits(values))
            after.append(_limits(updated))
            patch["limits"] = _stored(values | updated)
    if not patch:
        return None
    return {
        "botId": str(row["id"]),
        "botName": row["name"],
        "now": "; ".join(now),
        "after": "; ".join(after),
    }, patch


async def _apply(work: TenantWork, bot: UUID, patch: dict[str, object]) -> None:
    await work.connection.execute(
        """UPDATE bots SET model_connection_id=coalesce($2,model_connection_id),
        model=coalesce($3,model),memory_settings=coalesce($4::jsonb,memory_settings),
        sandbox_policy=coalesce($5,sandbox_policy),sandbox_settings=coalesce($6::jsonb,sandbox_settings),
        run_limits=coalesce($7::jsonb,run_limits),voice=CASE WHEN $8 THEN $9::jsonb ELSE voice END WHERE id=$1""",
        bot,
        patch.get("connection"),
        patch.get("model"),
        patch.get("memory"),
        patch.get("mode"),
        patch.get("sandbox"),
        patch.get("limits"),
        "voice" in patch,
        patch.get("voice"),
    )
    if "mode" in patch:
        await work.connection.execute("DELETE FROM bot_sandbox_shares WHERE bot_id=$1", bot)


def default_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/bot-defaults")

    def view(d: Defaults) -> JSONResponse:
        return JSONResponse(
            {
                "defaults": d.model_dump(mode="json"),
                "openNetworkAllowed": policy.enabled("AllowOpenSandboxNetwork"),
                "desktopAllowed": policy.enabled("AllowDesktopSandboxes"),
            }
        )

    async def process(
        request: Request,
        space: UUID,
        setting: str | None = None,
        proposed: Defaults | None = None,
        *,
        save: bool = False,
        fingerprint: str | None = None,
        admin: bool = False,
        sent: Callable[[], tuple[str, Defaults | None, str | None]] | None = None,
    ) -> Response:
        who, role = await auth.require_member(request, space)
        if (admin or setting) and role not in {"owner", "admin"}:
            raise Problem(403)
        # What the request carried is read only now that the caller is known to be allowed.
        if sent:
            setting, proposed, fingerprint = sent()
        async with TenantScope(pool.raw_pool, TenantContext(space, who.user_id)).begin() as work:
            db = work.connection
            if setting:
                await Bots._lock_tree(db, space)
            raw = await db.fetchval(
                "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE"
                if save
                else "SELECT settings FROM spaces WHERE id=$1",
                space,
            )
            stored = json.loads(raw).get("bot_defaults") or {}
            d = proposed or Defaults.from_storage(json.dumps(stored))
            if setting is None:
                return view(d)
            if setting not in _SETTINGS and not (setting == "lock" and proposed):
                raise Problem(400 if save else 404)
            if proposed or save:
                await validate(work, d, raw, policy)
            names = {
                r["id"]: r["name"] for r in await db.fetch("SELECT id,name FROM model_connections")
            }
            rows = await db.fetch(
                "SELECT * FROM bots WHERE NOT is_chat_host AND status<>'removed' ORDER BY name,id"
            )
            changes = []
            patches = {}
            text = [setting]
            for row in rows:
                pair = _change(row, d, setting, names)
                if pair:
                    change, patch = pair
                    changes.append(change)
                    patches[row["id"]] = patch
                    text.append(f"{row['id']}|{change['now']}|{change['after']}")
            expected = hashlib.sha256("\n".join(text).encode()).hexdigest()[:32]
            if not save or ((changes or not proposed) and fingerprint != expected):
                return JSONResponse(
                    {"setting": setting, "changes": changes, "fingerprint": expected},
                    status_code=409 if save else 200,
                )
            for bot, patch in patches.items():
                await _apply(work, bot, patch)
            if proposed:
                await db.execute(
                    """UPDATE spaces SET settings=jsonb_set(settings,'{bot_defaults}',$2::jsonb) WHERE id=$1""",
                    space,
                    d.stored(),
                )
                await follow_choice(work)
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,$4,'space',$2,$5)""",
                uuid7(),
                space,
                who.user_id,
                "space.bot_defaults_changed" if proposed else "space.bot_defaults_applied",
                json.dumps({"setting": setting, "bots": [str(b) for b in patches]}),
            )
            await work.commit()
            return view(d) if proposed else JSONResponse(changes)

    @router.get("")
    async def get(request: Request, space_id: UUID) -> Response:
        return await process(request, space_id)

    @router.put("")
    async def set_defaults(request: Request, space_id: UUID, body: Save) -> Response:
        return await process(
            request,
            space_id,
            "lock",
            save=True,
            sent=lambda: ("lock", body.defaults, body.fingerprint),
        )

    @router.post("/preview")
    async def preview(request: Request, space_id: UUID, body: Defaults) -> Response:
        return await process(request, space_id, "lock", body)

    @router.get("/apply/{setting}")
    async def preview_apply(request: Request, space_id: UUID, setting: str) -> Response:
        return await process(request, space_id, setting)

    @router.post("/apply")
    async def apply(request: Request, space_id: UUID, body: Apply) -> Response:
        return await process(
            request,
            space_id,
            save=True,
            admin=True,
            sent=lambda: (body.setting, None, body.fingerprint),
        )

    return router
