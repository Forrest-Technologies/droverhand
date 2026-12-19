"""Personal preferences and ordered space instruction blocks."""

import hashlib
import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import BAD_REQUEST_TYPE, Problem
from drover.spaces import require_space


class Appearance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    themeId: str
    mode: str
    accent: str = "theme"
    liveness: str = "trail-ticker"

    def errors(self) -> dict[str, list[str]]:
        errors = {}
        if len(self.themeId) > 40 or not re.fullmatch("[a-z]+(?:-[a-z]+)*", self.themeId):
            errors["ThemeId"] = ["Use a lowercase hyphenated theme id."]
        if self.mode not in {"system", "dark", "light", "black"}:
            errors["Mode"] = ["Choose a supported mode."]
        if self.accent not in {"theme", "orange", "green", "blue"}:
            errors["Accent"] = ["Choose a supported accent."]
        if self.liveness not in {"trail-ticker", "ticker", "edge-ticker", "trail", "edge", "all"}:
            errors["Liveness"] = ["Choose a supported liveness."]
        return errors


class Style(BaseModel):
    text: str | None = None


class Block(BaseModel):
    id: UUID | None = None
    name: str
    text: str | None = None
    enabled: StrictBool = True


def units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Instructions(BaseModel):
    blocks: list[Block] | None = None
    defaultStyle: str | None = None

    def snapshot(self) -> dict[str, object]:
        style = self.defaultStyle or ""
        return {
            "blocks": [
                {
                    "id": str(b.id),
                    "name": b.name,
                    "enabled": b.enabled,
                    "textLength": units(b.text or ""),
                    "textSha256": digest(b.text or ""),
                }
                for b in self.blocks or []
            ],
            "defaultStyleLength": units(style),
            "defaultStyleSha256": digest(style),
        }

    def merge(self, existing: "Instructions") -> "Instructions":
        style = (
            self.defaultStyle if self.defaultStyle is not None else existing.defaultStyle or ""
        ).strip()
        if units(style) > 4000:
            raise Problem(400, "Keep the space's default style under 4000 characters.")
        if self.blocks is None:
            return Instructions(blocks=existing.blocks, defaultStyle=style)
        if len(self.blocks) > 20:
            raise Problem(400, "A space can have up to 20 blocks of instructions.")
        remaining = {b.id for b in existing.blocks or []}
        names: set[str] = set()
        blocks = []
        total = 0
        for block in self.blocks:
            name = block.name.strip()
            text = (block.text or "").strip()
            if not name or units(name) > 100:
                raise Problem(400, "Give every block a name of up to 100 characters.")
            if units(text) > 8000:
                raise Problem(400, f'Keep each block under 8000 characters. "{name}" is longer.')
            if name.casefold() in names:
                raise Problem(
                    400,
                    "Give each block its own name, so a run's activity can say which ones it was given.",
                )
            names.add(name.casefold())
            total += units(text)
            if block.id is not None:
                if block.id not in remaining:
                    raise Problem(
                        400,
                        "Someone else changed these instructions while you were editing. Reload them and try again.",
                    )
                remaining.remove(block.id)
            blocks.append(
                Block(id=block.id or uuid4(), name=name, text=text, enabled=block.enabled)
            )
        if total > 32000:
            raise Problem(400, "Keep all the blocks together under 32000 characters.")
        return Instructions(blocks=blocks, defaultStyle=style)


async def load_instructions(work: TenantWork, space: UUID, *, lock: bool = False) -> Instructions:
    db = work.connection
    settings = await db.fetchval(
        "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE"
        if lock
        else "SELECT settings FROM spaces WHERE id=$1",
        space,
    )
    if settings is None:
        raise Problem(404)
    rows = await db.fetch(
        "SELECT id,name,text,enabled FROM space_instructions WHERE space_id=$1 ORDER BY position,id",
        space,
    )
    return Instructions(
        blocks=[Block.model_validate(dict(r)) for r in rows],
        defaultStyle=json.loads(settings).get("default_output_style", ""),
    )


def preference_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/account/appearance")
    async def appearance(request: Request) -> Appearance:
        user = (await auth.require(request)).user_id
        async with TenantScope(pool.raw_pool, TenantContext(user_id=user)).begin() as work:
            row = await work.connection.fetchrow(
                'SELECT theme_id AS "themeId",mode,accent,liveness FROM user_appearance WHERE user_id=$1',
                user,
            )
            if not row:
                raise Problem(404)
            return Appearance.model_validate(dict(row))

    @router.put("/account/appearance", status_code=204)
    async def save_appearance(request: Request, body: Appearance) -> Response:
        user = (await auth.require(request)).user_id
        if errors := body.errors():
            return JSONResponse(
                {
                    "title": "One or more validation errors occurred.",
                    "type": BAD_REQUEST_TYPE,
                    "status": 400,
                    "errors": errors,
                },
                status_code=400,
                media_type="application/problem+json",
            )
        async with TenantScope(pool.raw_pool, TenantContext(user_id=user)).begin() as work:
            await work.connection.execute(
                """INSERT INTO user_appearance(user_id,theme_id,mode,accent,liveness,updated_at)
              VALUES($1,$2,$3,$4,$5,now()) ON CONFLICT(user_id) DO UPDATE SET
              theme_id=$2,mode=$3,accent=$4,liveness=$5,updated_at=now()""",
                user,
                body.themeId,
                body.mode,
                body.accent,
                body.liveness,
            )
            await work.commit()
        return Response(status_code=204)

    @router.get("/account/style")
    async def style(request: Request) -> Style:
        user = (await auth.require(request)).user_id
        async with TenantScope(pool.raw_pool, TenantContext(user_id=user)).begin() as work:
            return Style(
                text=await work.connection.fetchval(
                    "SELECT text FROM user_output_styles WHERE user_id=$1", user
                )
                or ""
            )

    @router.put("/account/style", status_code=204)
    async def save_style(request: Request, body: Style) -> None:
        user = (await auth.require(request)).user_id
        text = (body.text or "").strip()
        if units(text) > 4000:
            raise Problem(400, "Keep your style under 4000 characters.")
        async with TenantScope(pool.raw_pool, TenantContext(user_id=user)).begin() as work:
            db = work.connection
            await db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", f"user-output-style:{user}"
            )
            if text:
                await db.execute(
                    """INSERT INTO user_output_styles(user_id,text) VALUES($1,$2)
                   ON CONFLICT(user_id) DO UPDATE SET text=$2,updated_at=now()""",
                    user,
                    text,
                )
            else:
                await db.execute("DELETE FROM user_output_styles WHERE user_id=$1", user)
            await work.commit()

    @router.get("/spaces/{space_id:uuid}/instructions")
    async def instructions(request: Request, space_id: UUID) -> Instructions:
        identity = await auth.require(request)
        await require_space(pool, identity, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            return await load_instructions(work, space_id)

    @router.put("/spaces/{space_id:uuid}/instructions")
    async def save_instructions(
        request: Request, space_id: UUID, body: Instructions
    ) -> Instructions:
        identity = await auth.require(request)
        if await require_space(pool, identity, space_id) not in {"admin", "owner"}:
            raise Problem(403)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            db = work.connection
            old = await load_instructions(work, space_id, lock=True)
            current = body.merge(old)
            if current == old:
                return current
            blocks = current.blocks or []
            await db.execute(
                "DELETE FROM space_instructions WHERE space_id=$1 AND NOT (id=ANY($2::uuid[]))",
                space_id,
                [b.id for b in blocks],
            )
            await db.executemany(
                """INSERT INTO space_instructions(id,space_id,name,text,enabled,position)
               VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(id) DO UPDATE SET name=$3,text=$4,enabled=$5,position=$6,updated_at=now()
               WHERE space_instructions.space_id=$2""",
                [(b.id, space_id, b.name, b.text, b.enabled, i) for i, b in enumerate(blocks)],
            )
            await db.execute(
                """UPDATE spaces SET settings=jsonb_set(settings,'{default_output_style}',to_jsonb($2::text)) WHERE id=$1""",
                space_id,
                current.defaultStyle,
            )
            await db.execute(
                """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
               VALUES($1,$2,'user',$3,'space.instructions_changed','space',$2,$4)""",
                uuid4(),
                space_id,
                identity.user_id,
                json.dumps({"before": old.snapshot(), "after": current.snapshot()}),
            )
            await work.commit()
            return current

    return router
