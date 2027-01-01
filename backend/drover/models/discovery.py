"""Discover models outside tenant transactions, checking connection identity on return."""

import json
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.models.catalog import project
from drover.models.connections import _view, uses_sign_in
from drover.policy import Policy
from drover.providers import (
    ProviderClientFactory,
    ProviderConfig,
    ProviderError,
    openai_api_efforts,
)
from drover.signins import load_signed_in_provider
from drover.vault import Vault


def speech_marks(model: str) -> dict[str, bool]:
    """KnownVoices.Mark: the speech marks a model's name implies. Conservative: an unknown name
    gets none, and keeps what the catalog already says. A speech model does not chat, so a bot is
    never offered it for tools."""
    name = model.lower()
    # As the reference reads it: "grok-voice" is the one name the transcribe exception applies to.
    realtime = (
        "realtime" in name
        or (name.startswith("gpt-live") and "transcribe" not in name)
        or (name.startswith("grok-voice") and "transcribe" not in name)
    )
    transcribes = not realtime and any(
        part in name for part in ("whisper", "transcribe", "speech-to-text", "stt", "parakeet")
    )
    speaks = (
        not realtime
        and not transcribes
        and any(part in name for part in ("tts", "kokoro", "orpheus", "phonon", "text-to-speech"))
    )
    if not (realtime or transcribes or speaks):
        return {}
    return {
        "speech_to_text": transcribes,
        "text_to_speech": speaks,
        "realtime_voice": realtime,
        "tool_calling": False,
    }


async def provider_config(
    work: TenantWork,
    space: UUID,
    row: asyncpg.Record,
    vault: Vault | None,
    model: str,
    policy: Policy,
) -> ProviderConfig:
    if (
        not policy.offers(row["kind"])
        or row["kind"] not in {"openai_compatible", "openai", "venice", "anthropic", "gemini"}
        or row["status"] == "disabled"
        or (row["kind"] == "openai_compatible" and not row["base_url"])
    ):
        raise ProviderError("Unavailable model connection.")
    key = None
    if row["auth_kind"] == "api_key":
        if vault is None or not row["secret_id"]:
            raise ProviderError("Missing provider key.")
        key = await vault.reveal(work, space, row["secret_id"], "model_key")
    elif row["auth_kind"] != "none":
        raise ProviderError("Unsupported credential type.")
    settings = await work.connection.fetchval("SELECT settings FROM spaces WHERE id=$1", space)
    if not settings:
        raise ProviderError("Unknown space.")
    private = (
        policy.enabled("AllowPrivateAddresses")
        and json.loads(settings).get("allow_private_addresses") is not False
    )
    return ProviderConfig(
        row["kind"],
        model,
        row["base_url"],
        key,
        allow_private_network=private,
        discovery_max_bytes=policy.limit("MaxModelListBytes"),
        stream_seconds=policy.limit("MaxModelStreamMinutes") * 60,
    )


def discovery_routes(
    auth: Authentication, pool: DatabasePool, vault: Vault | None, policy: Policy
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/model-connections/{connection_id:uuid}")

    async def inspect(
        request: Request, space: UUID, connection: UUID, *, test: bool
    ) -> dict[str, object]:
        identity, role = await auth.require_member(request, space)
        if role not in {"admin", "owner"}:
            raise Problem(403)
        scope = TenantScope(pool.raw_pool, TenantContext(space, identity.user_id))
        names: list[str] = []
        detected: dict[str, dict[str, object]] = {}
        success = False
        rejected = False
        message = None
        async with scope.begin() as work:
            original = await work.connection.fetchrow(
                "SELECT * FROM model_connections WHERE id=$1", connection
            )
            if not original:
                raise Problem(404)
            model = original["default_model"] or "discovery"
            personal = uses_sign_in(original)
            config = None
            if not personal:
                try:
                    config = await provider_config(work, space, original, vault, model, policy)
                except (ValueError, ProviderError):
                    pass
        if config is not None or personal:
            try:
                if config is not None:
                    async with ProviderClientFactory.create(config) as client:
                        models = await client.list_models()
                else:
                    if vault is None or not policy.offers(original["kind"]):
                        raise ProviderError("Unavailable model connection.")
                    async with await load_signed_in_provider(
                        pool, vault, policy, space, identity.user_id, connection, model
                    ) as signed_in:
                        models = await signed_in.list_models()
                if len(models) > policy.limit("MaxModelsPerConnection"):
                    rejected = True
                    raise ProviderError("Model list exceeds deployment policy.")
                names = list(
                    dict.fromkeys(
                        m.model_id
                        for m in models
                        if 0 < len(m.model_id) <= 200 and "\0" not in m.model_id
                    )
                )
                for model_info in models:
                    levels = model_info.reasoning_efforts
                    if config and config.openai_api:
                        levels = openai_api_efforts(model_info.model_id) or levels
                    if levels is not None:
                        detected[model_info.model_id] = {
                            "reasoning": bool(levels),
                            "reasoning_efforts": levels,
                            "default_reasoning_effort": model_info.default_reasoning_effort,
                        }
                    if model_info.reasoning is not None:
                        detected.setdefault(model_info.model_id, {}).update(
                            reasoning=model_info.reasoning,
                            max_output_tokens=model_info.max_output_tokens,
                        )
                success = True
                if test:
                    message = f"Connected. The endpoint lists {len(models)} models."
            except (ValueError, OSError, ProviderError):
                success = False
        if rejected:
            message = (
                "The provider's model list is larger than this server accepts, so it was not used."
            )
        elif not success:
            message = "The provider could not be reached. Check the connection and try again."
        async with scope.begin() as work:
            db = work.connection
            if not await db.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2 AND role IN ('admin','owner') FOR SHARE",
                space,
                identity.user_id,
            ):
                raise Problem(403)
            current = await db.fetchrow(
                "SELECT * FROM model_connections WHERE id=$1 FOR UPDATE", connection
            )
            if not current:
                raise Problem(404)
            if any(
                original[key] != current[key]
                for key in (
                    "kind",
                    "base_url",
                    "secret_id",
                    "auth_kind",
                    "status",
                    "last_checked_at",
                )
            ):
                raise Problem(409, "The connection changed. Try again.")
            if success:
                await db.execute(
                    "UPDATE model_catalog SET state='missing' WHERE model_connection_id=$1 AND NOT (model=ANY($2::text[]))",
                    connection,
                    names,
                )
                await db.execute(
                    """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
                                                capabilities,last_seen_at)
                    SELECT $1,$2,n,n,'available',m,now() FROM unnest($3::text[],$4::jsonb[]) AS f(n,m)
                    ON CONFLICT(space_id,model_connection_id,model) DO UPDATE SET state='available',
                      last_seen_at=now(),capabilities=model_catalog.capabilities||EXCLUDED.capabilities""",
                    space,
                    connection,
                    names,
                    [json.dumps(speech_marks(name) | detected.get(name, {})) for name in names],
                )
            result: dict[str, object] = {
                "succeeded": success,
                "failure": None if success else "rejected" if rejected else "unreachable",
                "message": message,
            }
            if test:
                if not personal and current["status"] != "disabled":
                    await db.execute(
                        "UPDATE model_connections SET last_checked_at=now(),status=$2 WHERE id=$1",
                        connection,
                        "ready" if success else "failed",
                    )
                changed = await db.fetchrow(
                    """SELECT c.*,s.status own_status,s.account_label FROM model_connections c
                       LEFT JOIN model_connection_credentials s
                       ON s.model_connection_id=c.id AND s.audience_user_id=$2 WHERE c.id=$1""",
                    connection,
                    identity.user_id,
                )
                if not changed:
                    raise Problem(404)
                result["connection"] = _view(changed)
            else:
                result["models"] = [
                    project(r, current)
                    for r in await db.fetch(
                        "SELECT * FROM model_catalog WHERE model_connection_id=$1 ORDER BY model",
                        connection,
                    )
                ]
            await work.commit()
            return result

    @router.post("/test")
    async def test_connection(
        request: Request, space_id: UUID, connection_id: UUID
    ) -> dict[str, object]:
        return await inspect(request, space_id, connection_id, test=True)

    @router.post("/models/refresh")
    async def refresh(request: Request, space_id: UUID, connection_id: UUID) -> dict[str, object]:
        return await inspect(request, space_id, connection_id, test=False)

    return router
