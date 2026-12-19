"""Install inert packages. Connecting a recipe is a separate administrator action."""

import hashlib
import json
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request, Response

from drover import audit
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.extensions.package import Connect, Package, Text, fill, local, parse
from drover.http import Problem
from drover.ids import uuid7
from drover.mcp import ConnectionBody, McpConnections, McpError
from drover.policy import Policy
from drover.spaces import require_space
from drover.vault import Vault


async def _describe(work: TenantWork, row: asyncpg.Record, policy: Policy) -> dict[str, object]:
    package = parse(row["package"], policy, stored=True)
    saved = json.loads(row["settings"])
    values = {
        s.key: saved[s.key] for s in package.settings if s.type != "secret" and s.key in saved
    }
    connection = None
    if recipe := package.recipe:
        cid = row["tool_connection_id"]
        state = (
            await work.connection.fetchrow(
                "SELECT status,last_error FROM tool_connections WHERE id=$1", cid
            )
            if cid
            else None
        )
        tools = (
            {
                r["name"]: r["id"]
                for r in await work.connection.fetch(
                    "SELECT id,name FROM tools WHERE tool_connection_id=$1 AND state='available'",
                    cid,
                )
            }
            if cid
            else {}
        )
        connection = recipe.view(values or package.defaults(), policy) | {
            "connectionId": cid,
            "status": state["status"] if state else None,
            "problem": state["last_error"] if state else None,
            "tools": [
                {"name": t.name, "why": t.why, "toolId": tools.get(t.name)}
                for t in recipe.suggestedTools
            ],
        }
    return package.view() | {
        "id": row["id"],
        "installedAt": row["installed_at"],
        "connection": connection,
        "filledSettings": values,
    }


def extension_routes(
    auth: Authentication, pool: DatabasePool, vault: Vault, policy: Policy
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    mcp = McpConnections(pool, vault, policy)

    async def access(
        request: Request, space: UUID, *, admin: bool = True
    ) -> tuple[UUID, TenantScope]:
        who = await auth.require(request)
        role = await require_space(pool, who, space)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return who.user_id, TenantScope(pool.raw_pool, TenantContext(space, who.user_id))

    @router.get("/extensions")
    async def installed(request: Request, space_id: UUID) -> list[dict[str, object]]:
        _, scope = await access(request, space_id, admin=False)
        async with scope.begin() as work:
            rows = await work.connection.fetch(
                "SELECT * FROM extension_installs ORDER BY installed_at DESC,id"
            )
            return [await _describe(work, row, policy) for row in rows]

    @router.get("/themes")
    async def themes(request: Request, space_id: UUID) -> list[dict[str, object]]:
        _, scope = await access(request, space_id, admin=False)
        async with scope.begin() as work:
            rows = await work.connection.fetch(
                "SELECT name,package FROM extension_installs ORDER BY installed_at DESC,id"
            )
        return [
            {
                "id": part.theme["id"],
                "name": part.theme["name"],
                "source": row["name"],
                "file": json.dumps(part.theme, ensure_ascii=False, separators=(",", ":")),
            }
            for row in rows
            for part in parse(row["package"], policy, stored=True).themes
        ]

    @router.post("/extensions/preview")
    async def preview(request: Request, space_id: UUID, body: Text) -> dict[str, object]:
        _, scope = await access(request, space_id)
        package = parse(body.package, policy)
        async with scope.begin() as work:
            existing = await work.connection.fetchval(
                "SELECT EXISTS(SELECT FROM extension_installs WHERE package_id=$1)", package.id
            )
        recipe = package.recipe
        connection = (
            recipe.view(package.defaults(), policy)
            | {"suggestedTools": [t.model_dump() for t in recipe.suggestedTools]}
            if recipe
            else None
        )
        return package.view() | {"alreadyInstalled": existing, "connection": connection}

    @router.post("/extensions", status_code=201)
    async def install(
        request: Request, response: Response, space_id: UUID, body: Text
    ) -> dict[str, object]:
        user, scope = await access(request, space_id)
        package = parse(body.package, policy)
        async with scope.begin() as work:
            db = work.connection
            await db.fetchval("SELECT id FROM spaces WHERE id=$1 FOR UPDATE", space_id)
            ids = {t.theme["id"] for t in package.themes}
            for previous in await db.fetch("SELECT package_id,package FROM extension_installs"):
                if previous["package_id"] == package.id or (
                    ids
                    and any(
                        t.theme["id"] in ids
                        for t in parse(previous["package"], policy, stored=True).themes
                    )
                ):
                    raise Problem(400, "This extension or one of its themes is already installed.")
            uid = uuid7()
            row = await db.fetchrow(
                """INSERT INTO extension_installs(id,space_id,package_id,name,description,content_hash,package,installed_by_user_id,installed_at)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,now()) RETURNING *""",
                uid,
                space_id,
                package.id,
                package.name.strip(),
                package.description,
                hashlib.sha256(body.package.encode()).hexdigest(),
                body.package,
                user,
            )
            if not row:
                raise Problem(409)
            await audit.record(
                db,
                space_id,
                user,
                "extension.imported",
                "extension",
                uid,
                None,
                _snapshot(row),
            )
            result = await _describe(work, row, policy)
            await work.commit()
        response.headers["Location"] = f"/api/spaces/{space_id}/extensions/{uid}"
        return result

    @router.post("/extensions/{extension_id:uuid}/connection")
    async def connect(
        request: Request, space_id: UUID, extension_id: UUID, body: Connect
    ) -> dict[str, object]:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM extension_installs WHERE id=$1", extension_id
            )
            if not row:
                raise Problem(404)
            if row["tool_connection_id"]:
                raise Problem(400, "Already connected.")
        package = parse(row["package"], policy, stored=True)
        try:
            spec = _connection(package, body)
            await mcp.create(space_id, user, spec[0], install_id=extension_id, settings=spec[1])
        except (ValueError, McpError):
            raise Problem(
                400, "Check the connection settings and confirm any local address."
            ) from None
        async with scope.begin() as work:
            current = await work.connection.fetchrow(
                "SELECT * FROM extension_installs WHERE id=$1", extension_id
            )
            if not current:
                raise Problem(404)
            return await _describe(work, current, policy)

    @router.delete("/extensions/{extension_id:uuid}", status_code=204)
    async def remove(request: Request, space_id: UUID, extension_id: UUID) -> None:
        user, scope = await access(request, space_id)
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                """SELECT tool_connection_id,package_id,name,content_hash
                   FROM extension_installs WHERE id=$1 FOR UPDATE""",
                extension_id,
            )
            if not row:
                raise Problem(404)
            cid = row["tool_connection_id"]
            if not cid:
                await work.connection.execute(
                    "DELETE FROM extension_installs WHERE id=$1", extension_id
                )
                await audit.record(
                    work.connection,
                    space_id,
                    user,
                    "extension.removed",
                    "extension",
                    extension_id,
                    _snapshot(row),
                    None,
                )
                await work.commit()
                return
        try:
            if not await mcp.remove(space_id, user, cid, install_id=extension_id):
                raise Problem(404)
        except ValueError:
            raise Problem(409) from None

    return router


def _snapshot(row: asyncpg.Record) -> dict[str, object]:
    """An installed extension as the audit log keeps it."""
    return {
        "package_id": row["package_id"],
        "name": row["name"],
        "content_hash": row["content_hash"],
    }


def _connection(package: Package, body: Connect) -> tuple[ConnectionBody, dict[str, str]]:
    recipe = package.recipe
    if not recipe:
        raise ValueError
    supplied = package.defaults() | (body.settings or {})
    if supplied.keys() != {s.key for s in package.settings}:
        raise ValueError
    values = {s.key: s.check(supplied[s.key]) for s in package.settings}
    kept = {s.key: values[s.key] for s in package.settings if s.type != "secret"}
    url = fill(recipe.url.strip(), kept)
    if local(url) and not body.acceptLocalAddress:
        raise ValueError
    header = fill(recipe.headerTemplate, values) if recipe.headerTemplate else body.headerValue
    if header and (recipe.auth != "header" or any(ord(c) < 32 or ord(c) == 127 for c in header)):
        raise ValueError
    return ConnectionBody(
        name=recipe.name,
        url=url,
        authKind=recipe.auth,
        headerName=recipe.headerName,
        headerValue=header,
    ), kept
