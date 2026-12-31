"""Image-only fallback via an explicit model choice, without sandbox privileges."""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any, Self
from uuid import uuid4

import asyncpg
import httpx
import pytest
from PIL import Image
from test_bots_postgres import _app, _seed
from test_image_tool import _seed as image_seed

from drover.accounts.credentials import Identity
from drover.agents import CanonicalMessage, ImagePart, TextPart
from drover.agents.attachments import FileChecks
from drover.agents.images import ImageBudget
from drover.data import DatabasePool
from drover.files.prepared import PreparedFiles
from drover.files.service import Files, attach_message_files
from drover.files.settings import FileSettings
from drover.limits import Selection
from drover.policy import DEFAULT
from drover.providers import ProviderClientFactory
from drover.vault import Vault
from drover.worker.image_reader import ImageReader
from drover.worker.meter import Meter


async def test_reader_choice_is_validated_preserved_and_clearable(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    seed = await _seed(database)
    owner = Identity(seed.owner_id, uuid4(), "owner-stamp")
    root = f"/api/spaces/{seed.space_id}/bots"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(app_pool, owner)), base_url="https://test"
    ) as client:
        created = await client.post(root, json={"name": "Reader", "instructions": "Read."})
        url = f"{root}/{created.json()['id']}/definition"
        choice = {"connectionId": str(seed.connection_id), "model": "eye"}
        body = {"modelSettings": {"imageReader": choice}}
        assert (await client.put(url, json=body)).status_code == 400
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
                capabilities,state,last_seen_at) VALUES($1,$2,'eye','Eye','{"vision":true}','available',now())""",
            seed.space_id,
            seed.connection_id,
        )
        saved = await client.put(url, json=body)
        assert saved.is_success, saved.text
        assert (await client.get(url)).json()["modelSettings"]["imageReader"] == choice
        assert (await client.put(url, json={"modelSettings": {"temperature": 0.2}})).is_success
        assert (await client.get(url)).json()["modelSettings"]["imageReader"] == choice
        assert (await client.put(url, json={"modelSettings": {"imageReader": None}})).is_success
        assert (await client.get(url)).json()["modelSettings"].get("imageReader") is None


async def test_text_bot_gets_description_with_no_sandbox(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim, _, _, _ = await image_seed(database)
    connection = await database.fetchval(
        "SELECT model_connection_id FROM bots WHERE id=$1", claim.bot
    )
    files = Files(app_pool, FileSettings(tmp_path), claim.space, claim.user)
    before = await files.attachment_rules(claim.thread)
    assert before and not before.model_reads_images and not before.has_sandbox
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
           capabilities,state,last_seen_at) VALUES($1,$2,'eye','Eye','{"vision":true}','available',now())""",
        claim.space,
        connection,
    )
    await database.execute(
        "UPDATE bots SET model_settings=$2::jsonb WHERE id=$1",
        claim.bot,
        json.dumps({"image_reader": {"connection_id": str(connection), "model": "eye"}}),
    )
    after = await files.attachment_rules(claim.thread)
    assert after and after.accepts_images and not after.has_sandbox
    assert not after.model_reads_images  # PDF page images still require native vision.
    restricted = replace(
        DEFAULT,
        values={**DEFAULT.values, "ModelProviders": "Restricted", "AllowedModelProviderKinds": ""},
    )
    disabled = Files(
        app_pool, FileSettings(tmp_path).constrained(restricted), claim.space, claim.user
    )
    blocked = await disabled.attachment_rules(claim.thread)
    assert blocked and not blocked.accepts_images
    stream = BytesIO()
    Image.new("RGB", (14, 14), "blue").save(stream, format="PNG")

    async def chunks() -> AsyncIterator[bytes]:
        yield stream.getvalue()

    result = await files.upload_thread(claim.thread, "sample.png", chunks(), len(stream.getvalue()))
    assert result.file, result.problem
    image = result.file.id
    message = uuid4()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           VALUES($1,$2,$3,$4,2,'user',$3,$5::jsonb)""",
        message,
        claim.space,
        claim.user,
        claim.thread,
        json.dumps([{"type": "image", "file_id": str(image)}]),
    )
    await database.execute("UPDATE runs SET trigger_message_id=$2 WHERE id=$1", claim.run, message)
    async with files.scope.begin() as work:
        await attach_message_files(work, files.settings, claim.thread, message, claim.user, [image])
        await work.commit()

    class Client:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            pass

        async def get_response(self, messages: list[Any], options: dict[str, Any]) -> Any:
            from types import SimpleNamespace

            assert len(messages) == 2 and options["tools"] == []
            assert all("private prompt" not in m.text for m in messages)
            assert messages[1].contents[1].type == "data"
            return SimpleNamespace(
                messages=[SimpleNamespace(text="Blue square")],
                finish_reason="stop",
                usage_details={"input_token_count": 33, "output_token_count": 3},
            )

    monkeypatch.setattr(ProviderClientFactory, "create", lambda config: Client())
    checks = FileChecks()
    reader = ImageReader(
        connection,
        "eye",
        Meter(app_pool, claim, DEFAULT, Selection.create(connection, "picture-model", {})),
        Vault([secrets.token_bytes(32)]),
        files.settings,
        PreparedFiles(),
        checks,
        ImageBudget(),
    )
    described = await reader.describe(
        CanonicalMessage(
            "user",
            [TextPart("private prompt"), ImagePart(image, "sample.png")],
            message_id=str(message),
        )
    )
    assert described.untrusted and isinstance(described.parts[1], TextPart)
    assert "Blue square" in described.parts[1].text
    assert (
        await database.fetchval(
            "SELECT input_tokens FROM usage_records WHERE run_id=$1 AND model='eye'", claim.run
        )
        == 33
    )
    await database.execute("UPDATE bots SET model_settings='{}' WHERE id=$1", claim.bot)
    with pytest.raises(PermissionError):
        await checks.before_inference()


async def test_run_delivers_picture_only_to_the_chosen_reader(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uuid import UUID

    from aiohttp import web
    from test_run_shaping_postgres import _chunks, _world

    from drover.worker.execute import Runner
    from drover.worker.runtime import Runtime

    monkeypatch.setenv("Files__Root", str(tmp_path))
    async with _world(database, app_pool) as world:
        prefix, client = world.prefix, world.client
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1", UUID(world.bot)
        )
        tested = await client.post(f"{prefix}/model-connections/{connection}/test")
        assert tested.json()["succeeded"], tested.text
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
                capabilities,state,last_seen_at) VALUES($1,$2,'eye','Eye','{"vision":true}','available',now())""",
            world.space,
            connection,
        )
        saved = await client.put(
            f"{prefix}/bots/{world.bot}/definition",
            json={
                "modelSettings": {"imageReader": {"connectionId": str(connection), "model": "eye"}}
            },
        )
        assert saved.is_success, saved.text
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        route = f"{prefix}/threads/{thread}"
        rules = (await client.get(route + "/attachment-rules")).json()
        assert rules["modelReadsImages"] and not rules["hasSandbox"]
        image = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(image, format="PNG")
        uploaded = await client.post(route + "/files?name=photo.png", content=image.getvalue())
        assert uploaded.status_code == 201, uploaded.text

        def reply(body: dict[str, Any]) -> web.Response:
            if body["model"] == "eye":
                message = {"role": "assistant", "content": "A cobalt square."}
                if body.get("stream"):
                    return _chunks(message, "stop")
                return web.json_response(
                    {
                        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    }
                )
            return _chunks({"role": "assistant", "content": "It is blue."}, "stop")

        world.reply[0] = reply
        sent = await client.post(
            route + "/messages",
            json={"text": "Private question", "fileIds": [uploaded.json()["id"]]},
        )
        assert sent.status_code == 202, sent.text
        assert await Runner(app_pool, Runtime(app_pool, world.vault).execute).run_one()
        status = await world.status(UUID(sent.headers["location"].rsplit("/", 1)[1]))
        assert status["status"] == "completed", status["error"]
        eyes = [body for body in world.called if body["model"] == "eye"]
        assert len(eyes) == 1
        assert not eyes[0].get("tools")
        assert "image_url" in json.dumps(eyes[0]) and "Private question" not in json.dumps(eyes[0])
        primary = json.dumps([body for body in world.called if body["model"] == "local-test"])
        assert "A cobalt square." in primary and "image_url" not in primary
