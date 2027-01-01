from __future__ import annotations

import secrets
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.files.preview import sanitize_html
from drover.files.service import FileCleanupError
from drover.files.storage import LocalFiles, storage_key
from drover.files.store import FileStore


async def _client(
    app: object, tickets: Tickets, identity: Identity, base_url: str = "https://app.example.test"
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),  # type: ignore[arg-type]
        base_url=base_url,
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot, sandbox_tool = uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Files','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
                                      capabilities,operator_capabilities,last_seen_at)
           VALUES($1,$2,'text','Text','available','{}','{}',now())""",
        space,
        connection,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Files','files','','',$3,'text','private','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
                             definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','sandbox.run','Run','Run','{}','sandbox-run','write',
                  'available',now(),now())""",
        sandbox_tool,
        space,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,is_direct,
                                   granted_by_user_id)
           VALUES($1,$2,$3,'allow','current',false,$4)""",
        space,
        bot,
        sandbox_tool,
        owner.user_id,
    )
    return owner, member, space, bot


async def test_file_routes_preserve_tenants_quota_preview_and_cleanup(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(
        tmp_path / "stored",
        max_file_bytes=64,
        max_space_bytes=64,
        preview_origin="https://preview.example.test",
        app_origin="https://app.example.test",
        sandbox_available=True,
    )
    app = create_app(app_pool, tickets, file_settings=settings)
    async with (
        await _client(app, tickets, owner) as owner_client,
        await _client(app, tickets, member) as member_client,
    ):
        prefix = f"/api/spaces/{space}"
        main = await owner_client.put(f"{prefix}/bots/{bot}/main-thread")
        assert main.status_code == 200
        thread = main.json()["id"]
        rules = await owner_client.get(f"{prefix}/threads/{thread}/attachment-rules")
        assert rules.json() == {
            "maxFileBytes": 64,
            "maxFilesPerMessage": 10,
            "modelReadsImages": False,
            "hasSandbox": False,
        }

        png = (
            b"\x89PNG\r\n\x1a\n"
            + b"\x00\x00\x00\rIHDR"
            + (2).to_bytes(4, "big")
            + (3).to_bytes(4, "big")
        )
        refused = await owner_client.post(
            f"{prefix}/threads/{thread}/files?name=private.png", content=png
        )
        assert refused.status_code == 422
        assert refused.json()["refusal"] == "private_conversation"

        uploaded = await owner_client.post(
            f"{prefix}/threads/{thread}/files?name=../../note.md",
            content=b"hello",
            headers={"content-type": "application/octet-stream"},
        )
        assert uploaded.status_code == 201
        file_id = uploaded.json()["id"]
        assert uploaded.json()["name"] == "note.md"
        downloaded = await owner_client.get(f"{prefix}/files/{file_id}")
        assert downloaded.content == b"hello"
        native = f"{prefix}/files/{file_id}/native-preview"
        assert (await member_client.get(native)).status_code == 404
        shown_native = await owner_client.get(native)
        assert shown_native.headers["cache-control"] == "no-store"
        assert shown_native.json() == {
            "markdown": "hello",
            "pages": None,
            "image": None,
            "diagram": None,
            "refusal": None,
        }
        assert (await owner_client.get(f"{prefix}/files/rules")).status_code == 200
        assert downloaded.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in downloaded.headers["content-security-policy"]
        assert (await member_client.get(f"{prefix}/files/{file_id}")).status_code == 404
        assert (await owner_client.delete(f"{prefix}/files/{file_id}")).status_code == 204
        assert not await database.fetchval("SELECT true FROM files WHERE id=$1", UUID(file_id))

        html = b"<script>x</script><p>safe</p>"
        uploaded = await owner_client.post(
            f"{prefix}/threads/{thread}/files?name=page.html", content=html
        )
        html_id = uploaded.json()["id"]
        minted = await owner_client.post(f"{prefix}/files/{html_id}/preview")
        grant = minted.json()["grant"]
        assert grant and "preview.example.test" in minted.json()["address"]
        assert (await owner_client.get("/preview/file", params={"grant": grant})).status_code == 404
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://preview.example.test"
        ) as preview:
            extra = await owner_client.post(f"{prefix}/files/{html_id}/preview")
            revoked = extra.json()["grant"]
            revoke = await owner_client.post(
                f"{prefix}/files/{html_id}/preview/revoke", json={"grant": revoked}
            )
            assert revoke.status_code == 204
            assert (
                await preview.get("/preview/file", params={"grant": revoked})
            ).status_code == 404
            sanitizer_threads: list[int] = []

            def record_thread(source: str) -> str:
                sanitizer_threads.append(threading.get_ident())
                return sanitize_html(source)

            monkeypatch.setattr("drover.files.routes.sanitize_html", record_thread)
            shown = await preview.get("/preview/file", params={"grant": grant})
            assert shown.status_code == 200
            # Parsing up to 2 MiB of HTML must not stall the event loop.
            assert sanitizer_threads and threading.get_ident() not in sanitizer_threads
            assert "<p>safe</p>" in shown.text and "script" not in shown.text
            assert "script-src 'none'" in shown.headers["content-security-policy"]
            assert (await preview.get("/preview/file", params={"grant": grant})).status_code == 404
        assert (await owner_client.delete(f"{prefix}/files/{html_id}")).status_code == 204

        project = await owner_client.post(
            f"{prefix}/projects",
            json={"name": "Files", "description": "", "instructions": "", "botIds": []},
        )
        assert project.status_code == 201
        project_id = project.json()["id"]
        assert UUID(project_id).version == 7
        assert project.json()["botIds"] is None
        assert project.json()["createdAt"].endswith("+00:00")
        project_path = f"{prefix}/projects/{project_id}"
        assert (await member_client.put(project_path, json={"name": "Refused"})).status_code == 403
        assert (await member_client.delete(project_path)).status_code == 403
        assert (await owner_client.get(prefix + "/projects/")).json()[0]["id"] == project_id
        added = await owner_client.post(
            f"{prefix}/projects/{project_id}/files?name=short.txt", content=b"file"
        )
        temporary = added.json()["file"]["id"]
        target = f"{prefix}/projects/{project_id}/files/{temporary}"
        assert (await member_client.delete(target)).status_code == 403
        assert (await owner_client.delete(target)).status_code == 204
        assert (await owner_client.delete(target)).status_code == 404
        first = await owner_client.post(
            f"{prefix}/projects/{project_id}/files?name=one.txt", content=b"a" * 40
        )
        assert first.status_code == 201
        project_file = first.json()["file"]["id"]
        full = await owner_client.post(
            f"{prefix}/projects/{project_id}/files?name=two.txt", content=b"b" * 40
        )
        assert full.status_code == 422 and full.json()["refusal"] == "space_full"
        assert len((await owner_client.get(f"{prefix}/projects/{project_id}/files")).json()) == 1
        assert (
            await member_client.get(f"{prefix}/projects/{project_id}/files/{project_file}")
        ).content == b"a" * 40
        stored_path = settings.root / space.hex / UUID(project_file).hex
        assert stored_path.is_file()
        assert (await owner_client.delete(project_path)).status_code == 204
        missing = await owner_client.get(project_path)
        assert missing.status_code == 404 and missing.content == b""
        assert not stored_path.exists()
        assert not await database.fetchval(
            "SELECT true FROM pending_file_deletions WHERE project_id=$1", UUID(project_id)
        )
        assert (
            await database.fetchval("SELECT stored_file_bytes FROM spaces WHERE id=$1", space) == 0
        )

        from dataclasses import replace

        from drover.files.cleanup import UploadCleanup

        old = await owner_client.post(
            f"{prefix}/threads/{thread}/files?name=old.txt", content=b"expired"
        )
        old_id = UUID(old.json()["id"])
        old_path = settings.root / space.hex / old_id.hex
        assert old_path.is_file()
        await database.execute(
            "UPDATE files SET created_at=now()-interval '8 days' WHERE id=$1", old_id
        )
        assert await UploadCleanup(app_pool, replace(settings, unsent_upload_days=0)).sweep() == 0
        sweeper = UploadCleanup(app_pool, settings)
        assert await sweeper.sweep() == 1
        assert not old_path.exists()
        assert await sweeper.sweep() == 0
        assert (
            await database.fetchval("SELECT stored_file_bytes FROM spaces WHERE id=$1", space) == 0
        )


async def test_project_download_keeps_temporary_bytes_until_the_response_is_sent(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, _, space, _ = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, file_settings=FileSettings(tmp_path / "stored"))
    async with await _client(app, tickets, owner) as client:
        projects = f"/api/spaces/{space}/projects"
        made = await client.post(
            projects,
            json={"name": "Downloads", "description": "", "instructions": "", "botIds": []},
        )
        files = f"{projects}/{made.json()['id']}/files"
        added = await client.post(f"{files}?name=notes.txt", content=b"notes")
        file = UUID(added.json()["file"]["id"])
        temporary = tmp_path / "temporary"

        @asynccontextmanager
        async def materialize(
            store: FileStore, owner_space: UUID, key: str, limit: int
        ) -> AsyncIterator[Path]:
            assert (owner_space, key, limit) == (space, storage_key(space, file), 5)
            if unavailable:
                raise OSError("provider details")
            temporary.write_bytes(b"notes")
            try:
                yield temporary
            finally:
                temporary.unlink()

        unavailable = False
        monkeypatch.setattr(FileStore, "open", materialize)
        response = await client.get(f"{files}/{file}", headers={"range": "bytes=1-3"})
        assert response.status_code == 206
        assert response.content == b"ote"
        assert response.headers["cache-control"] == "private, no-store"
        assert not temporary.exists()
        invalid = await client.get(f"{files}/{file}", headers={"range": "bytes=9-10"})
        assert invalid.status_code == 416
        assert not temporary.exists()
        unavailable = True
        failed = await client.get(f"{files}/{file}")
        assert failed.status_code == 503
        assert "provider details" not in failed.text


async def test_a_removed_projects_files_are_all_deleted_and_a_repeat_finishes_the_rest(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, member, space, _ = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    settings = FileSettings(tmp_path / "stored")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with (
        await _client(app, tickets, owner) as client,
        await _client(app, tickets, member) as member_client,
    ):
        made = await client.post(
            f"/api/spaces/{space}/projects",
            json={"name": "Many files", "description": "", "instructions": "", "botIds": []},
        )
        path = f"/api/spaces/{space}/projects/{made.json()['id']}"
        added = await client.post(f"{path}/files?name=first.txt", content=b"kept")
        first = UUID(added.json()["file"]["id"])
        # One claim takes 100 files, so a project of 151 needs a second one.
        folder = settings.root / space.hex
        others = [uuid4() for _ in range(150)]
        for other in others:
            (folder / other.hex).write_bytes(b"kept")
        async with database.transaction():
            # The rows are copies, so the triggers that check who adds a file stay out of it.
            await database.execute("SET LOCAL session_replication_role=replica")
            await database.execute(
                """INSERT INTO files
                   SELECT (jsonb_populate_record(f, jsonb_build_object('id',other,
                     'series_id',other,
                     'storage_key',replace(f.storage_key,replace(f.id::text,'-',''),
                                           replace(other::text,'-',''))))).*
                     FROM files f, unnest($2::uuid[]) other WHERE f.id=$1""",
                first,
                others,
            )
        stuck = folder / first.hex
        delete = LocalFiles.delete

        def refuse_one(store: LocalFiles, owner_space: UUID, key: str) -> None:
            if stuck.name in key:
                raise OSError("The disk refused.")
            delete(store, owner_space, key)

        monkeypatch.setattr(LocalFiles, "delete", refuse_one)
        with pytest.raises(FileCleanupError):
            await client.delete(path)
        assert [file.name for file in folder.iterdir()] == [stuck.name]
        monkeypatch.setattr(LocalFiles, "delete", delete)
        assert (await member_client.delete(path)).status_code == 403
        assert stuck.is_file()
        assert (await client.delete(path)).status_code == 404
        assert not list(folder.iterdir())
        assert await database.fetchval("SELECT count(*) FROM pending_file_deletions") == 0


async def test_attachment_rules_follow_running_provider_and_chat_audience(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from io import BytesIO

    from PIL import Image
    from test_sandbox_execution_postgres import ScriptedProvider

    from drover.vault import Vault

    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    monkeypatch.setenv("Files__Root", str(tmp_path))
    monkeypatch.delenv("Sandbox__Available", raising=False)
    provider = ScriptedProvider()
    app = create_app(app_pool, tickets, vault=vault, sandbox_provider=provider)
    prefix = f"/api/spaces/{space}"
    async with await _client(app, tickets, owner) as client:
        thread = (await client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
        path = f"{prefix}/threads/{thread}/attachment-rules"
        assert not (await client.get(path)).json()["hasSandbox"]
        await database.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, member.user_id
        )
        assert (await client.get(path)).json()["hasSandbox"]
        photo = BytesIO()
        Image.new("RGB", (8, 8), "blue").save(photo, format="PNG")
        upload = f"{prefix}/threads/{thread}/files?name=photo.png"
        refused = await client.post(upload, content=photo.getvalue())
        assert refused.status_code == 422
        assert refused.json()["refusal"] == "model_cannot_read_images"
    monkeypatch.setenv("Sandbox__Available", "true")
    app = create_app(app_pool, tickets, vault=vault)
    async with await _client(app, tickets, owner) as client:
        assert not (await client.get(path)).json()["hasSandbox"]
