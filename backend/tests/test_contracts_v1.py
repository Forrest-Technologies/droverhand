"""Prove the Python server against contracts/openapi (v1.json, SSE fixtures) and contracts/voice."""

from __future__ import annotations

import json
import re
import secrets
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any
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
from drover.schedules.contracts import InitiativeSpendBody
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
    assert spec["info"]["version"] == "1.11.0"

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


def test_v1_initiative_currency_fields_are_additive() -> None:
    schemas = json.loads(OPENAPI_V1.read_bytes())["components"]["schemas"]
    spend_schema = schemas["InitiativeSpendBody"]
    assert "costByCurrency" not in spend_schema["required"]
    assert spend_schema["properties"]["costByCurrency"]["additionalProperties"]["type"] == [
        "number",
        "string",
    ]
    for response in ("BotInitiativeResponse", "PersonInitiativeResponse"):
        assert "budgetStopReason" not in schemas[response]["required"]
        assert "currency_mismatch" in schemas[response]["properties"]["budgetStopReason"]["enum"]

    payload = {
        "cost": "2.25",
        "currency": "USD",
        "inputTokens": 100,
        "outputTokens": 20,
        "hasUnpricedCalls": False,
    }
    legacy = InitiativeSpendBody.model_validate(payload)
    assert "costByCurrency" not in legacy.model_dump(mode="json")
    mixed = InitiativeSpendBody.model_validate(
        payload | {"costByCurrency": {"EUR": "3.125", "USD": 2.25}}
    )
    assert mixed.model_dump(mode="json")["costByCurrency"] == {"EUR": 3.125, "USD": 2.25}


_NOTHING: dict[str, Any] = {}


def _resolve(document: dict[str, Any], schema: Any) -> dict[str, Any]:
    while isinstance(schema, dict) and "$ref" in schema:
        target: Any = document
        for part in schema["$ref"].split("/")[1:]:
            target = target[part]
        schema = target
    return schema if isinstance(schema, dict) else _NOTHING


def _options(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for key in ("anyOf", "oneOf", "allOf") for item in schema.get(key, [])]


def _variants(document: dict[str, Any], schema: Any) -> list[dict[str, Any]]:
    """The non-null schemas a value may match, with references and unions opened."""
    schema = _resolve(document, schema)
    if options := _options(schema):
        return [found for item in options for found in _variants(document, item)]
    return [] if schema.get("type") == "null" else [schema]


def _kinds(schema: dict[str, Any]) -> set[str]:
    kind = schema.get("type") or []
    return {kind} if isinstance(kind, str) else set(kind)


def _nullable(document: dict[str, Any], schema: Any) -> bool:
    schema = _resolve(document, schema)
    return "null" in _kinds(schema) or any(_nullable(document, o) for o in _options(schema))


def _types(variants: list[dict[str, Any]], *, exported: bool) -> set[str]:
    found = {kind for schema in variants for kind in _kinds(schema)} - {"null"}
    # The .NET export writes every number as "number or numeric text".
    return found - {"string"} if exported and found & {"integer", "number"} else found


def _items(variants: list[dict[str, Any]]) -> dict[str, Any] | None:
    items = [item["items"] for item in variants if "items" in item]
    return {"anyOf": items} if items else None


class _Comparison:
    """What v1 says of a body against another description of the same body."""

    def __init__(
        self, contract: dict[str, Any], other: dict[str, Any], *, exported: bool, request: bool
    ) -> None:
        self.contract = contract
        self.other = other
        self.exported = exported
        self.request = request
        self.drift: list[str] = []
        # Places v1 describes and the other side leaves open, so nothing below them was compared.
        self.untyped: list[str] = []
        self._seen: set[tuple[frozenset[int], frozenset[int]]] = set()

    def compare(self, expected: Any, actual: Any, path: str) -> None:
        wanted, given = _variants(self.contract, expected), _variants(self.other, actual)
        # Some shapes contain themselves. The documents outlive this, so their ids are stable.
        pair = (frozenset(map(id, wanted)), frozenset(map(id, given)))
        if pair in self._seen:
            return
        self._seen.add(pair)
        wanted_types = _types(wanted, exported=True)
        given_types = _types(given, exported=self.exported)
        if wanted_types and not given_types:
            self.untyped.append(path)
            return
        # A request may accept more than v1 promises. A response may not say anything else.
        agrees = wanted_types <= given_types if self.request else wanted_types == given_types
        if wanted_types and not agrees:
            self.drift.append(f"{path}: v1 {sorted(wanted_types)}, here {sorted(given_types)}")
            return
        wanted_items, given_items = _items(wanted), _items(given)
        if wanted_items:
            if given_items:
                self.compare(wanted_items, given_items, path + "[]")
            else:
                self.untyped.append(path + "[]")
        wanted_fields = {k: v for item in wanted for k, v in item.get("properties", {}).items()}
        given_fields = {k: v for item in given for k, v in item.get("properties", {}).items()}
        if wanted_fields and not given_fields:
            self.untyped.append(path)
            return
        for name, field in wanted_fields.items():
            where = f"{path}.{name}"
            if name not in given_fields:
                self.drift.append(f"{where}: missing here")
                continue
            if self.exported and _nullable(self.contract, field) != _nullable(
                self.other, given_fields[name]
            ):
                self.drift.append(f"{where}: null is allowed on one side only")
            self.compare(field, given_fields[name], where)


def _json_schema(part: dict[str, Any]) -> dict[str, Any]:
    schema: dict[str, Any] = part.get("content", {}).get("application/json", {}).get("schema", {})
    return schema


def _v1_bodies(contract: dict[str, Any]) -> Iterator[tuple[str, str, str, dict[str, Any]]]:
    """Every JSON body v1 describes: method, path, "request" or the status, and its schema."""
    for path, item in contract["paths"].items():
        for method, operation in item.items():
            bodies = {"request": operation.get("requestBody", {}), **operation["responses"]}
            for name, body in bodies.items():
                if schema := _json_schema(body):
                    yield method.upper(), path, name, schema


def test_comparison_sees_each_way_a_body_can_drift() -> None:
    row = {"type": "object", "properties": {"id": {"type": "string"}, "n": {"type": "integer"}}}
    contract = {"row": row}
    expected = {"type": "array", "items": {"$ref": "#/row"}}

    def result(actual: dict[str, Any], *, exported: bool = False) -> tuple[int, int]:
        check = _Comparison(contract, {}, exported=exported, request=False)
        check.compare(expected, actual, "body")
        return len(check.drift), len(check.untyped)

    def rows(**fields: object) -> dict[str, Any]:
        return {"type": "array", "items": {"type": "object", "properties": fields}}

    text, number = {"type": "string"}, {"type": "integer"}
    assert result(rows(id=text, n=number)) == (0, 0)
    assert result(rows(id=text)) == (1, 0)
    assert result(rows(id=text, n={"anyOf": [number, text]})) == (1, 0)
    assert result(rows(id=text, n={"type": ["integer", "null"]}), exported=True) == (1, 0)
    # Losing the type is not agreement.
    assert result({"type": "array", "items": {"type": "object"}}) == (0, 1)
    assert result({"type": "array"}) == (0, 1)
    assert result({}) == (0, 1)


def test_typed_python_bodies_have_the_v1_fields_and_types() -> None:
    contract = json.loads(OPENAPI_V1.read_bytes())
    server = _app_no_db().openapi()
    operations = {
        (method.upper(), _shape(path)): operation
        for path, item in server["paths"].items()
        for method, operation in item.items()
    }
    drift: list[str] = []
    untyped: list[str] = []
    for method, path, name, expected in _v1_bodies(contract):
        operation = operations[method, _shape(path)]
        body = (
            operation.get("requestBody", {})
            if name == "request"
            else operation["responses"].get(name, {})
        )
        check = _Comparison(contract, server, exported=False, request=name == "request")
        check.compare(expected, _json_schema(body), f"{method} {path} {name}")
        drift += check.drift
        untyped += check.untyped
    assert not drift, "\n".join(drift)
    # These bodies are plain dicts in Python. The wire check in conftest.py compares the replies the
    # tests receive with backend/reference, which the next test holds to v1. Lower this number when
    # a route gains a type. A higher one means a route lost its type.
    assert len(untyped) == 170, "\n".join(untyped)


def test_the_reference_every_reply_is_checked_against_agrees_with_v1() -> None:
    contract = json.loads(OPENAPI_V1.read_bytes())
    reference = OPENAPI_V1.parents[2] / "backend" / "reference"
    schemas = json.loads((reference / "schemas.json").read_bytes())
    names: dict[tuple[str, str, str], str | None] = {}
    for route in json.loads((reference / "contracts.json").read_bytes()):
        for method in route["methods"] or []:
            key = (method, _shape(route["path"]))
            names[(*key, "request")] = route["request"]
            for reply in route["responses"]:
                names[(*key, str(reply["statusCode"]))] = reply["schema"]
    drift: list[str] = []
    for method, path, name, expected in _v1_bodies(contract):
        where = f"{method} {path} {name}"
        known = names.get((method, _shape(path), name))
        if known is None:
            drift.append(f"{where}: no reference schema")
            continue
        root = schemas[known]
        check = _Comparison(contract, root, exported=True, request=name == "request")
        check.compare(expected, root, where)
        drift += check.drift + [f"{place}: untyped" for place in check.untyped]
    assert not drift, "\n".join(drift)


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


def test_your_chats_share_the_optional_thread_marker() -> None:
    spec = json.loads(OPENAPI_V1.read_bytes())
    paths = spec["paths"]["/api/spaces/{spaceId}/chats"]
    assert paths["get"]["operationId"] == "ListYourChats"
    assert paths["post"]["operationId"] == "StartChat"
    for method, code, name in (("get", "200", "SideChatPage"), ("post", "201", "ThreadSummary")):
        response = paths[method]["responses"][code]["content"]["application/json"]
        assert response["schema"]["$ref"] == "#/components/schemas/" + name
    summary = spec["components"]["schemas"]["ThreadSummary"]
    assert summary["properties"]["isYours"]["type"] == "boolean"
    assert "isYours" not in summary["required"]


def _schema(spec: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        found = spec["components"]["schemas"][name]
        assert isinstance(found, dict)
        return found
    return schema


def _check(spec: dict[str, Any], schema: dict[str, Any], value: object, path: str) -> None:
    schema = _schema(spec, schema)
    if "anyOf" in schema:
        errors: list[str] = []
        for option in schema["anyOf"]:
            try:
                _check(spec, option, value, path)
                return
            except AssertionError as exc:
                errors.append(str(exc))
        raise AssertionError(path + ": " + "; ".join(errors))
    if "oneOf" in schema:
        matched = 0
        errors = []
        for option in schema["oneOf"]:
            try:
                _check(spec, option, value, path)
                matched += 1
            except AssertionError as exc:
                errors.append(str(exc))
        assert matched == 1, path + ": " + "; ".join(errors)
        return
    if value is None:
        types = schema.get("type")
        allowed = types if isinstance(types, list) else [types]
        assert (
            "null" in allowed
            or schema.get("enum") == [None]
            or (isinstance(schema.get("enum"), list) and None in schema["enum"])
        ), path
        return
    if "enum" in schema:
        assert value in schema["enum"], path
    types = schema.get("type")
    if types:
        allowed = types if isinstance(types, list) else [types]
        kind = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
            list: "array",
            dict: "object",
        }[type(value)]
        assert kind in allowed or (kind == "integer" and "number" in allowed), path
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check(spec, schema.get("items", {}), item, f"{path}[{index}]")
    if isinstance(value, dict):
        for field in schema.get("required", []):
            assert field in value, f"{path} missing {field}"
        for field, child in value.items():
            if field in schema.get("properties", {}):
                _check(spec, schema["properties"][field], child, f"{path}.{field}")


def test_stage_1a_payloads_match_v1() -> None:
    spec = json.loads(OPENAPI_V1.read_bytes())
    schemas = spec["components"]["schemas"]
    planned = {
        "number": 1,
        "revision": 1,
        "title": "Plan",
        "stage": "planned",
        "blocked": "",
        "memberId": None,
        "botId": None,
        "resumeStage": None,
        "needsReview": False,
        "reviewUserId": None,
        "reviewRequestedAt": None,
        "reviewRequestedBy": None,
        "hasLiveRun": False,
        "liveRunId": None,
        "liveThreadId": None,
        "assigneeUnavailable": False,
        "body": "",
        "summary": "",
        "parents": [],
        "comments": [],
        "more": False,
    }
    blocked = {**planned, "stage": "blocked", "blocked": "Wait", "resumeStage": "planned"}
    complete = {**planned, "stage": "complete", "summary": "Shipped"}
    _check(spec, schemas["ProjectBoardCardView"], planned, "planned")
    _check(spec, schemas["ProjectBoardCardView"], blocked, "blocked")
    _check(spec, schemas["ProjectBoardCardView"], complete, "complete")
    _check(
        spec,
        schemas["ProjectBoardNewCard"],
        {"requestId": str(uuid4()), "title": "Hold", "body": "", "blocked": "Wait"},
        "new-blocked",
    )
    _check(
        spec,
        schemas["FileWorkResult"],
        {
            "capture": {
                "id": str(uuid4()),
                "body": "Note",
                "source": "chat",
                "sourceRef": str(uuid4()),
                "isIdea": False,
                "filedAt": None,
                "filedProjectId": None,
                "filedNumber": None,
                "discardedAt": None,
                "createdAt": "2027-01-02T00:00:00+00:00",
            }
        },
        "capture-branch",
    )
    _check(spec, schemas["FileWorkResult"], {"card": planned}, "card-branch")
    assert planned["memberId"] is None and planned["botId"] is None
    assert planned["resumeStage"] is None
    _check(
        spec,
        schemas["ProjectsDesk"],
        {
            "needsYou": [],
            "myWork": [],
            "inFlight": [],
            "closedCount": 0,
            "closedProjects": [],
            "captures": [],
            "quietDays": 7,
            "repositoriesAllowed": False,
        },
        "desk",
    )
    _check(
        spec,
        schemas["ProjectBoardBoardView"],
        {
            "repositoriesAllowed": True,
            "members": [],
            "cards": [],
            "droppedCount": 0,
            "closedAt": None,
        },
        "board",
    )
    _check(
        spec,
        schemas["BoardGitSource"],
        {
            "id": str(uuid4()),
            "name": "github/sample",
            "finishMerge": False,
            "reviewBotId": None,
            "automationEnabled": False,
        },
        "source",
    )


@pytest.mark.asyncio
async def test_stage_1a_http_responses_match_v1(app_pool: DatabasePool) -> None:
    spec = json.loads(OPENAPI_V1.read_bytes())
    schemas = spec["components"]["schemas"]
    owner = await Accounts(app_pool).create_first(
        "owner@contracts.test", "Owner", secrets.token_urlsafe(24)
    )
    tickets = Tickets([Fernet.generate_key()])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        space = (await client.get("/api/session")).json()["spaces"][0]["id"]
        project = (
            (await client.post(f"/api/spaces/{space}/projects", json={"name": "Hub"}))
            .raise_for_status()
            .json()["id"]
        )
        model, bot = uuid4(), uuid4()
        from drover.data import TenantContext, TenantScope

        async with TenantScope(
            app_pool.raw_pool, TenantContext(UUID(space), owner.user_id)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
                   VALUES($1,$2,'Sample','openai','none','space','ready')""",
                model,
                UUID(space),
            )
            await work.connection.execute(
                """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                   model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
                   VALUES($1,$2,'Writer','writer','','',$3,'model','private','{}','active',0,$4)""",
                bot,
                UUID(space),
                model,
                owner.user_id,
            )
            await work.commit()
        thread = (
            (
                await client.post(
                    f"/api/spaces/{space}/bots/{bot}/threads", json={"title": "Private"}
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        captured = (
            (
                await client.post(
                    f"/api/spaces/{space}/threads/{thread}/file-work",
                    json={"requestId": str(uuid4()), "body": "Private note"},
                )
            )
            .raise_for_status()
            .json()
        )
        assert set(captured) == {"capture"}
        _check(spec, schemas["FileWorkResult"], captured, "http-capture")
        filed = (
            (
                await client.post(
                    f"/api/spaces/{space}/threads/{thread}/file-work",
                    json={
                        "requestId": str(uuid4()),
                        "body": "Ship notes",
                        "projectId": project,
                        "title": "Launch notes",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert set(filed) == {"card"}
        assert filed["card"]["memberId"] is None
        assert filed["card"]["botId"] is None
        assert filed["card"]["resumeStage"] is None
        _check(spec, schemas["FileWorkResult"], filed, "http-card")
        desk = (await client.get(f"/api/spaces/{space}/projects/desk")).raise_for_status().json()
        _check(spec, schemas["ProjectsDesk"], desk, "http-desk")
        settings = (
            (await client.get(f"/api/spaces/{space}/projects/settings")).raise_for_status().json()
        )
        _check(spec, schemas["ProjectSettings"], settings, "http-settings")
