"""Exercise owner-only picture lifecycle through the ASGI boundary."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import httpx
from fixed_authentication import FixedAuthentication
from PIL import Image, PngImagePlugin
from test_bots_postgres import _app, _request, _seed

from drover.accounts.credentials import Identity
from drover.bots.contracts import BotAvatarBody, UpdateBotRequest
from drover.bots.looks import look_routes
from drover.bots.service import Access, Bots
from drover.data import DatabasePool
from drover.files.settings import FileSettings
from drover.policy import DEFAULT


async def test_appearance(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    seed = await _seed(database)
    bot = await Bots(app_pool).create(
        Access(seed.space_id, seed.owner_id), _request(seed, "Portrait")
    )
    identity = Identity(seed.owner_id, uuid4(), "owner-stamp")
    app = _app(app_pool, identity)
    app.include_router(
        look_routes(
            FixedAuthentication(identity, app_pool), app_pool, FileSettings(tmp_path), DEFAULT, None
        )
    )
    path = f"/api/spaces/{seed.space_id}/bots/{bot.id}/look"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        assert (await client.get(path + "/options")).status_code == 200
        assert (
            await client.post(path + "/generate", json={"description": "portrait", "count": 0})
        ).status_code == 400
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,capabilities,last_seen_at)
             VALUES($1,$2,'gpt-image-1','Image','available','{"image_generation":true}',now())""",
            seed.space_id,
            seed.connection_id,
        )
        picture = BytesIO()
        Image.new("RGB", (20, 20), "blue").save(picture, format="PNG")
        with patch(
            "drover.bots.looks.generate", new_callable=AsyncMock, return_value=picture.getvalue()
        ) as render:
            generated = await client.post(
                path + "/generate", json={"description": "portrait", "count": 1}
            )
            assert generated.status_code == 200 and len(generated.json()["options"]) == 1
            render.assert_awaited_once()
        for method, suffix in [
            ("POST", "sheet"),
            ("POST", "animation"),
            ("GET", "animation/job"),
            ("POST", "animation/job/accept"),
        ]:
            assert (await client.request(method, path + "/" + suffix)).status_code == 410
        assert (await client.post(path + "/picture", content=b"not an image")).status_code == 422
        for encoding in ("PNG", "JPEG", "WEBP"):
            stream = BytesIO()
            tags = PngImagePlugin.PngInfo()
            tags.add_text("comment", "private-metadata")
            Image.new("RGB", (320, 280), "green").save(stream, format=encoding, pnginfo=tags)
            response = await client.post(path + "/picture", content=stream.getvalue())
            assert response.status_code == 201, response.text
            obj = response.json()
            assert obj["width"] == obj["height"] == 256
            assert obj["contentType"] == "image/png"
            assert response.headers["location"].endswith(obj["id"])
            assert _stripped(tmp_path)
            target = path + "/files/" + obj["id"]
            if encoding == "PNG":
                from uuid import UUID

                bots = Bots(app_pool, files=FileSettings(tmp_path))
                access = Access(seed.space_id, seed.owner_id)
                face = uuid4()
                kept = await bots.update(
                    access,
                    bot.id,
                    UpdateBotRequest(
                        avatar=BotAvatarBody(fileId=UUID(obj["id"])), simliFaceId=str(face)
                    ),
                )
                assert kept and kept.simliFaceId == face and kept.avatar.liveFace
                assert (await client.delete(target)).status_code == 404
                changed = await bots.update(
                    access,
                    bot.id,
                    UpdateBotRequest(talkingAvatarId="ava4", avatar=BotAvatarBody(emoji="A")),
                )
                assert changed and changed.simliFaceId is None and changed.talkingAvatarId == "ava4"
            else:
                assert (await client.delete(target)).status_code == 204
            assert (await client.delete(target)).status_code == 404
            assert (
                await database.fetchval(
                    "SELECT stored_file_bytes FROM spaces WHERE id=$1", seed.space_id
                )
                == 0
            )
        assert (await client.delete(path + "/animation/job")).status_code == 404
        assert (await client.delete(path + "/animation")).status_code == 204
        assert (await client.delete(path)).status_code == 204


def _stripped(root: Path) -> bool:
    return all(b"private-metadata" not in f.read_bytes() for f in root.rglob("*") if f.is_file())
