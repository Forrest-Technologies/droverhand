"""Prove the Python server against contracts/openapi (v1.json, SSE fixtures) and contracts/voice."""

from __future__ import annotations

import json
import re
import secrets
import struct
from pathlib import Path
from unittest.mock import create_autospec
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.ids import uuid7
from drover.vault import Vault
from drover.voice.video import MAX_FRAMES_IN_FLIGHT, Picture

REPO = Path(__file__).resolve().parents[2]
OPENAPI_V1 = REPO / "contracts" / "openapi" / "v1.json"
SSE_FIXTURES = REPO / "contracts" / "openapi" / "sse" / "fixtures.json"
VOICE_FIXTURES = REPO / "contracts" / "voice" / "fixtures"
_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})


def _shape(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", "{}", path.rstrip("/"))


def _app_no_db() -> FastAPI:
    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    return create_app(
        db,
        Tickets([Fernet.generate_key()]),
        vault=Vault([secrets.token_bytes(32)]),
    )


def test_every_v1_openapi_operation_is_registered_on_the_python_server() -> None:
    spec = json.loads(OPENAPI_V1.read_bytes())
    assert spec["openapi"] == "3.2.0"
    assert spec["info"]["version"] == "1.0.0"

    contract_ops = {
        (method.upper(), _shape(path))
        for path, item in spec["paths"].items()
        for method in item
        if method.lower() in _METHODS
    }
    assert len(contract_ops) >= 288

    app = _app_no_db()
    python_ops = {
        (method.upper(), _shape(path))
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method.lower() in _METHODS
    }
    missing = sorted(contract_ops - python_ops)
    assert not missing, f"Operations in contracts/openapi/v1.json missing from Python: {missing}"


@pytest.mark.asyncio
async def test_openapi_schema_route_is_not_exposed_by_the_python_server() -> None:
    app = _app_no_db()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://drover.example.org",
    ) as client:
        response = await client.get("/openapi/v1.json")
    assert response.status_code == 404
    assert '"openapi"' not in response.text


@pytest.mark.asyncio
async def test_sse_wire_headers_cursor_precedence_and_delegation_replay_match_fixtures(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    fixtures = json.loads(SSE_FIXTURES.read_bytes())
    protocol = fixtures["protocol"]
    cursor_error = protocol["cursorError"]

    email = f"sse-{uuid4().hex[:8]}@example.test"
    password = f"Pass-{secrets.token_urlsafe(12)}"
    accounts = Accounts(app_pool)
    existing = await database.fetchval("SELECT count(*) FROM users")
    created = (
        await accounts.create_first(email, "SSE Owner", password)
        if existing == 0
        else await accounts.register(email, "SSE Owner", password, None)
    )
    space_id = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id = $1 AND role = 'owner' LIMIT 1",
        created.user_id,
    )
    assert isinstance(space_id, UUID)

    app = create_app(
        app_pool,
        Tickets([Fernet.generate_key()]),
        vault=Vault([secrets.token_bytes(32)]),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://drover.example.org",
    ) as client:
        csrf = await client.get("/api/antiforgery")
        assert csrf.status_code == 204
        client.headers["X-XSRF-TOKEN"] = client.cookies["XSRF-TOKEN"]
        sign_in = await client.post("/api/sign-in", json={"email": email, "password": password})
        assert sign_in.status_code == 200
        client.headers["X-XSRF-TOKEN"] = client.cookies["XSRF-TOKEN"]

        conn = await client.post(
            f"/api/spaces/{space_id}/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Sample",
                "baseUrl": "https://models.example.org/v1",
                "apiKey": secrets.token_hex(16),
                "defaultModel": "sample-model",
            },
        )
        bot = await client.post(
            f"/api/spaces/{space_id}/bots",
            json={
                "name": "Lead",
                "instructions": "Answer.",
                "modelConnectionId": conn.json()["id"],
                "model": "sample-model",
            },
        )
        bot_id = UUID(bot.json()["id"])
        thread = await client.put(f"/api/spaces/{space_id}/bots/{bot_id}/main-thread")
        thread_id = UUID(thread.json()["id"])

        root_run_id = uuid7()
        child_run_id = uuid7()
        await database.execute(
            """INSERT INTO runs (id, space_id, thread_id, bot_id, principal_user_id, trigger,
                   root_run_id, depth, status, tainted, attempt, last_event_seq)
               VALUES ($1, $2, $3, $4, $5, 'message', $1, 0, 'completed', false, 1, 4)""",
            root_run_id,
            space_id,
            thread_id,
            bot_id,
            created.user_id,
        )
        await database.execute(
            """INSERT INTO runs (id, space_id, thread_id, bot_id, principal_user_id, trigger,
                   parent_run_id, root_run_id, depth, status, tainted, attempt, last_event_seq)
               VALUES ($1, $2, $3, $4, $5, 'delegation', $6, $6, 1, 'completed', false, 1, 0)""",
            child_run_id,
            space_id,
            thread_id,
            bot_id,
            created.user_id,
            root_run_id,
        )
        events = [
            (1, root_run_id, "run.queued", '{"status":"queued"}'),
            (2, root_run_id, "run.started", '{"status":"running"}'),
            # Child completion must not terminate the root stream.
            (3, child_run_id, "run.completed", '{"status":"completed"}'),
            (4, root_run_id, "run.completed", '{"status":"completed"}'),
        ]
        for seq, run_id, event_type, data in events:
            await database.execute(
                """INSERT INTO run_events (space_id, root_run_id, seq, run_id, thread_id,
                       audience_user_id, type, data, created_at)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, now())""",
                space_id,
                root_run_id,
                seq,
                run_id,
                thread_id,
                created.user_id,
                event_type,
                data,
            )

        route = f"/api/spaces/{space_id}/runs/{root_run_id}/events"

        # Invalid cursors match protocol.cursorError.
        for params, headers in (
            ({"after": "-1"}, {}),
            ({"after": "0"}, {"Last-Event-ID": ""}),
            ({"after": "0"}, {"Last-Event-ID": "-1"}),
            ({"after": "0"}, {"Last-Event-ID": "not-a-number"}),
        ):
            bad = await client.get(route, params=params, headers=headers)
            assert bad.status_code == cursor_error["status"], (params, headers, bad.text)
            assert bad.headers["content-type"].startswith(cursor_error["contentType"])
            assert bad.json()["title"] == cursor_error["title"]

        # Omitting both cursors replays from seq 1 through terminal root event (seq 4), not stopping at child seq 3.
        full = await client.get(route)
        assert full.status_code == 200
        for header_name, expected_value in protocol["responseHeaders"].items():
            assert full.headers[header_name].startswith(expected_value)
        ids_full = [
            int(line.removeprefix("id: ").strip())
            for line in full.text.splitlines()
            if line.startswith("id: ")
        ]
        assert ids_full == [1, 2, 3, 4]

        # Last-Event-ID wins over ?after=0.
        resumed = await client.get(route, params={"after": "0"}, headers={"Last-Event-ID": "2"})
        assert resumed.status_code == 200
        ids_resumed = [
            int(line.removeprefix("id: ").strip())
            for line in resumed.text.splitlines()
            if line.startswith("id: ")
        ]
        assert ids_resumed == [3, 4]


def test_voice_avatar_frame_wire_layout_and_fixtures() -> None:
    fixture_files = sorted(VOICE_FIXTURES.glob("*.json"))
    assert len(fixture_files) >= 10
    for path in fixture_files:
        assert isinstance(json.loads(path.read_bytes()), dict)

    assert MAX_FRAMES_IN_FLIGHT == 3
    sample_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 12
    binary = Picture(jpeg=sample_jpeg, answer=2, audio_ms=480).encode(binary=True)
    assert isinstance(binary, bytes)
    assert binary[:8] == bytes.fromhex("445256460001face")
    flags, length = struct.unpack_from("<BI", binary, 8)
    assert flags == 0x03
    assert length == len(sample_jpeg)
    (answer,) = struct.unpack_from("<q", binary, 13)
    (audio_ms,) = struct.unpack_from("<i", binary, 21)
    assert (answer, audio_ms) == (2, 480)
    assert binary[25:] == sample_jpeg

    json_frame = Picture(jpeg=sample_jpeg, answer=2, audio_ms=480).encode(binary=False)
    assert isinstance(json_frame, dict)
    assert json_frame["type"] == "avatar_frame"
    assert json_frame["avatarAnswer"] == 2
    assert json_frame["avatarAudioMs"] == 480
