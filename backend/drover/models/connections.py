"""Connection lifecycle, with private sign-in projections and transactional key changes."""

import json
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, SecretStr

from drover import audit
from drover.accounts.routes import Authentication
from drover.catalog.kinds import KINDS
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.meaning.index import keep_index
from drover.policy import Policy
from drover.providers.transport import outbound_host, private_literal
from drover.threads.host import chat_model
from drover.vault import Vault

_API = {k["kind"]: k for k in KINDS if not k["signIn"]}


# The previous server left auth_kind at api_key for personal plans. The catalog
# identifies those providers even when a connection predates the Python server.
SIGN_IN_KINDS = tuple(str(k["kind"]) for k in KINDS if k["signIn"])


def uses_sign_in(row: asyncpg.Record) -> bool:
    return row["auth_kind"] == "sign_in" or row["kind"] in SIGN_IN_KINDS


PROVIDER_NAMES = {k["kind"]: k["displayName"] for k in KINDS}
PLAN_KINDS = frozenset(str(k["kind"]) for k in KINDS if k["personalPlan"])
# Names that never reach a public address: one label, and the endings kept for private networks.
_PRIVATE_ENDINGS = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def costs_nothing(kind: str | None, address: str | None) -> bool:
    """Whether a call without a price is known to add no cost: it went through a personal plan, or to
    a private address. A public name that resolves to a private address is not looked up here."""
    if kind in PLAN_KINDS:
        return True
    if not address:
        return False
    try:
        host = outbound_host(address, allow_private_network=True).rstrip(".").lower()
        if private_literal(address):
            return True
    except ValueError:
        return False
    return ("." not in host and ":" not in host) or host.endswith(_PRIVATE_ENDINGS)


class NewConnection(BaseModel):
    name: str
    kind: str
    baseUrl: str | None = None
    defaultModel: str | None = None
    apiKey: SecretStr | None = None


class NewKey(BaseModel):
    apiKey: SecretStr


def _key(value: SecretStr) -> str:
    key = value.get_secret_value().strip()
    if not key or len(key) > 512 or any(c.isspace() or not c.isprintable() for c in key):
        raise Problem(400, "Paste the key without spaces or line breaks.")
    return key


def normalize_azure(value: str | None, model: str | None) -> tuple[str | None, str | None]:
    if not value:
        return value, model
    try:
        url = urlsplit(value.strip())
        if (
            url.scheme != "https"
            or not url.hostname
            or not url.hostname.endswith((".openai.azure.com", ".services.ai.azure.com"))
            or url.username is not None
            or url.fragment
            or (
                url.query
                and not all(p.lower().startswith("api-version=") for p in url.query.split("&"))
            )
        ):
            return value, model
    except ValueError:
        return value, model
    path = [p for p in url.path.split("/") if p]
    normalized = f"https://{url.netloc}/openai/v1/"
    if not url.query and path in ([], ["openai", "v1"]):
        return normalized, model
    if len(path) >= 3 and path[:2] == ["openai", "deployments"]:
        return normalized, model if model and model.strip() else unquote(path[2])
    return value, model


def _address(value: str | None) -> str:
    address = (value or "").strip()
    try:
        url = urlsplit(address)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.port == 0
            or len(address) > 2048
            or any(c.isspace() or not c.isprintable() for c in address)
        ):
            raise ValueError
        outbound_host(address, allow_private_network=True)
        if url.username is not None or any(c in address for c in "?#\\"):
            raise Problem(
                400,
                "Leave credentials, a query, and a fragment out of the address. Enter the key separately.",
            )
    except ValueError as exc:
        raise Problem(
            400, "Enter the address of the server, starting with http:// or https://."
        ) from exc
    return address


def _view(row: asyncpg.Record) -> dict[str, object]:
    balance = json.loads(row["balance"] or "{}") or {}
    signin = None
    if uses_sign_in(row):
        status = row.get("own_status")
        label = row.get("account_label")
        state = "none" if status is None else "active"
        if status == "needs_sign_in":
            state = "needs_sign_in" if label else "signed_out"
        signin = {"status": state, "accountLabel": label}
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "baseUrl": row["base_url"],
        "hasKey": row["secret_id"] is not None,
        "status": row["status"],
        "defaultModel": row["default_model"],
        "balances": balance.get("amounts", []),
        "balanceReadAt": balance.get("read_at"),
        "lastCheckedAt": row["last_checked_at"],
        "signIn": signin,
    }


async def connection_view(
    pool: DatabasePool,
    space_id: UUID,
    user_id: UUID,
    connection_id: UUID,
) -> dict[str, object] | None:
    """Read one connection through the same private projection as the list route."""
    async with TenantScope(pool.raw_pool, TenantContext(space_id, user_id)).begin() as work:
        row = await work.connection.fetchrow(
            """SELECT c.*,s.status own_status,s.account_label
                 FROM model_connections c
                 LEFT JOIN model_connection_credentials s
                   ON s.model_connection_id=c.id AND s.audience_user_id=$1
                WHERE c.space_id=$2 AND c.id=$3""",
            user_id,
            space_id,
            connection_id,
        )
    return None if row is None else _view(row)


def model_routes(
    auth: Authentication, pool: DatabasePool, vault: Vault | None, policy: Policy
) -> APIRouter:
    router = APIRouter(prefix="/api")
    path = "/spaces/{space_id:uuid}/model-connections"

    async def access(request: Request, space: UUID, *, write: bool = False) -> UUID:
        identity, role = await auth.require_member(request, space)
        if write and role not in {"owner", "admin"}:
            raise Problem(403)
        return identity.user_id

    @router.get("/model-provider-kinds")
    async def providers(request: Request) -> list[dict[str, object]]:
        await auth.require(request)
        return [k for k in KINDS if policy.offers(str(k["kind"]))]

    @router.get(path)
    async def connections(request: Request, space_id: UUID) -> list[dict[str, object]]:
        user = await access(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            rows = await work.connection.fetch(
                """SELECT c.*,s.status own_status,s.account_label
                FROM model_connections c LEFT JOIN model_connection_credentials s
                ON s.model_connection_id=c.id AND s.audience_user_id=$1
                WHERE c.space_id=$2 ORDER BY c.name,c.id""",
                user,
                space_id,
            )
            return [_view(r) for r in rows]

    @router.post(path, status_code=201)
    async def create(
        request: Request, response: Response, space_id: UUID, body: NewConnection
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        provider = _API.get(body.kind)
        if not provider or not policy.offers(body.kind):
            raise Problem(400, "Choose an available API provider.")
        name = body.name.strip()
        if not name or len(name) > 200:
            raise Problem(400, "Give the connection a name of up to 200 characters.")
        url, default = (
            normalize_azure(body.baseUrl, body.defaultModel)
            if body.kind == "openai_compatible"
            else (body.baseUrl, body.defaultModel)
        )
        if len(default or "") > 200 or "\0" in (default or ""):
            raise Problem(400, "The default model name is too long.")
        base = None if provider["addressRule"] == "fixed" else _address(url)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if base and private_literal(base):
                settings = json.loads(
                    await work.connection.fetchval(
                        "SELECT settings FROM spaces WHERE id=$1", space_id
                    )
                )
                if (
                    not policy.enabled("AllowPrivateAddresses")
                    or settings.get("allow_private_addresses") is False
                ):
                    raise Problem(
                        400,
                        "This server does not allow connections to private addresses, and that address is one. Use a public address, or ask the operator to allow private addresses.",
                    )
            secret = None
            if body.apiKey and body.apiKey.get_secret_value().strip():
                if not vault:
                    raise Problem(503)
                secret = await vault.store(work, space_id, user, "model_key", _key(body.apiKey))
            row = await work.connection.fetchrow(
                """INSERT INTO model_connections(id,space_id,name,kind,base_url,
                auth_kind,credential_scope,secret_id,default_model,status)
                VALUES ($1,$2,$3,$4,$5,$6,'space',$7,$8,'pending') RETURNING *""",
                uuid4(),
                space_id,
                name,
                body.kind,
                base,
                "api_key" if secret else "none",
                secret,
                (default or "").strip() or None,
            )
            if not row:
                raise Problem(409)
            await audit.record(
                work.connection,
                space_id,
                user,
                "model.connection_created",
                "model_connection",
                row["id"],
                about={"kind": row["kind"]},
            )
            await work.commit()
        response.headers["location"] = f"/api/spaces/{space_id}/model-connections"
        return _view(row)

    @router.put(path + "/{connection_id:uuid}/key")
    async def replace(
        request: Request, space_id: UUID, connection_id: UUID, body: NewKey
    ) -> dict[str, object]:
        user = await access(request, space_id, write=True)
        if vault is None:
            raise Problem(503)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            old = await db.fetchrow(
                "SELECT kind,secret_id FROM model_connections WHERE id=$1 FOR UPDATE", connection_id
            )
            if not old:
                raise Problem(404)
            if old["kind"] not in _API:
                raise Problem(400, "Sign in to this provider instead.")
            secret = await vault.store(work, space_id, user, "model_key", _key(body.apiKey))
            row = await db.fetchrow(
                """UPDATE model_connections SET secret_id=$2,auth_kind='api_key',status='pending',
                quota_windows=NULL,balance=NULL,last_checked_at=NULL WHERE id=$1 RETURNING *""",
                connection_id,
                secret,
            )
            if not row:
                raise Problem(409)
            if old["secret_id"]:
                await db.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind='model_key'", old["secret_id"]
                )
            await audit.record(
                work.connection,
                space_id,
                user,
                "model.connection_key_set",
                "model_connection",
                row["id"],
                about={"kind": row["kind"]},
            )
            await work.commit()
            return _view(row)

    @router.delete(path + "/{connection_id:uuid}", status_code=204)
    async def delete(request: Request, space_id: UUID, connection_id: UUID) -> None:
        user = await access(request, space_id, write=True)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            settings = await db.fetchval(
                "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE", space_id
            )
            row = await db.fetchrow(
                "SELECT * FROM model_connections WHERE id=$1 FOR UPDATE", connection_id
            )
            if not row:
                raise Problem(404)
            count = await db.fetchval(
                "SELECT count(*) FROM bots WHERE NOT is_chat_host AND model_connection_id=$1",
                connection_id,
            )
            if count:
                raise Problem(
                    409,
                    "1 bot uses this connection. Choose another model for it first."
                    if count == 1
                    else f"{count} bots use this connection. Choose another model for them first.",
                )
            if (json.loads(settings).get("chats") or {}).get("model_connection_id") == str(
                connection_id
            ):
                settings = await db.fetchval(
                    "UPDATE spaces SET settings=settings-'chats' WHERE id=$1 RETURNING settings",
                    space_id,
                )
            if await db.fetchval(
                "SELECT true FROM bots WHERE is_chat_host AND model_connection_id=$1", connection_id
            ):
                next_id, model = await chat_model(work, connection_id)
                await db.execute(
                    "UPDATE bots SET model_connection_id=$1,model=$2 WHERE is_chat_host",
                    next_id,
                    model,
                )
                defaults = json.loads(settings).get("bot_defaults") or {}
                if defaults.get("model_connection_id") == str(connection_id):
                    settings = await db.fetchval(
                        """UPDATE spaces SET settings=jsonb_set(settings,'{bot_defaults}',
                            settings->'bot_defaults' || jsonb_build_object(
                                'model_connection_id',$2::uuid,'model',$3::text))
                        WHERE id=$1 RETURNING settings""",
                        space_id,
                        next_id,
                        model,
                    )
            if str(connection_id) in settings:
                raise Problem(409, "Choose another default model for this space first.")
            own = await db.fetchval(
                """DELETE FROM model_connection_credentials WHERE model_connection_id=$1
                AND audience_user_id=$2 RETURNING secret_id""",
                connection_id,
                user,
            )
            await db.execute(
                "DELETE FROM model_catalog WHERE model_connection_id=$1", connection_id
            )
            await db.execute(
                "UPDATE usage_records SET model_connection_id=NULL WHERE model_connection_id=$1",
                connection_id,
            )
            await db.execute(
                """UPDATE threads SET model_connection_id=NULL, model=NULL,
                   reasoning_effort=CASE WHEN bot_id<>space_id THEN reasoning_effort END,
                   web_search=CASE WHEN bot_id<>space_id THEN web_search END
                   WHERE model_connection_id=$1""",
                connection_id,
            )
            try:
                await db.execute("DELETE FROM model_connections WHERE id=$1", connection_id)
            except asyncpg.ForeignKeyViolationError as exc:
                raise Problem(409, "This connection is still in use.") from exc
            await keep_index(work, space_id)
            await db.execute("DELETE FROM secrets WHERE id=$1 OR id=$2", own, row["secret_id"])
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,'model.connection_removed','model_connection',$4,$5)""",
                uuid4(),
                space_id,
                user,
                connection_id,
                json.dumps({"before": {"kind": row["kind"]}}),
            )
            await work.commit()

    return router
