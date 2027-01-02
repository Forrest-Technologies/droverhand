"""A plain member is refused every operation the previous server kept for space admins.

reference/admin_operations.json names those operations and the status a member is answered with:
403, or 404 where the operation is hidden from other members. It was read from the previous
server's route registrations (RequireSpaceRole).
"""

import json
import os
import re
import secrets
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault

_REFERENCE = Path(__file__).parents[1] / "reference"


def _shape(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", "{}", path.rstrip("/"))


def _sample(schema: dict[str, Any], root: dict[str, Any], depth: int = 0) -> Any:
    """A value that passes the schema, so a refusal is the role's and not the body's."""
    if depth > 6:
        return None
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return _sample(root["components"]["schemas"][name], root, depth + 1)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [option for option in schema[key] if option.get("type") != "null"]
            return _sample(options[0], root, depth + 1) if options else None
    if "allOf" in schema:
        return _sample(schema["allOf"][0], root, depth + 1)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {
            name: _sample(child, root, depth + 1)
            for name, child in schema.get("properties", {}).items()
            if name in schema.get("required", [])
        }
    if kind == "string":
        if schema.get("format") == "uuid":
            return str(uuid4())
        if schema.get("format") == "date-time":
            return "2026-12-18T00:00:00Z"
        return "a" * max(schema.get("minLength", 1), 1)
    if kind == "integer":
        return max(schema.get("minimum", 1), schema.get("exclusiveMinimum", 0) + 1)
    if kind == "number":
        return 1
    if kind == "boolean":
        return True
    if kind == "array":
        items = schema.get("items", {})
        return [_sample(items, root, depth + 1)] if schema.get("minItems") else []
    return {}


async def test_member_is_refused_every_admin_operation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(f"{uuid4()}@example.test", "A", secrets.token_urlsafe(24))
    member = await accounts._create(
        f"{uuid4()}@example.test", "C", secrets.token_urlsafe(24), first=False, terms=None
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
    model, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Model','openai','none','space','ready')""",
        model,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,
                created_by_user_id)
           VALUES($1,$2,'Probe','probe','','',$3,'model','private','{}','active',0,$4)""",
        bot,
        space,
        model,
        owner.user_id,
    )
    expected = json.loads((_REFERENCE / "admin_operations.json").read_bytes())
    names = {
        (method, _shape(row["path"])): row["name"]
        for row in json.loads((_REFERENCE / "contracts.json").read_bytes())
        for method in row["methods"] or []
        if row["name"] in expected
    }
    assert set(names.values()) == expected.keys()
    api = app.openapi()
    bearer = {"Authorization": "Bearer " + tickets.issue("access", member)}

    def fill(match: re.Match[str]) -> str:
        if match.group(1) == "number":
            return "1"
        name = match.group(1).split(":")[0]
        return str(space if name == "space_id" else bot if name == "bot_id" else uuid4())

    answered = set()
    wrong = []
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        for path, item in sorted(api["paths"].items()):
            for method, operation in sorted(item.items()):
                name = names.get((method.upper(), _shape(path)))
                if name is None or name in answered:
                    continue
                answered.add(name)
                options: dict[str, Any] = {}
                content = operation.get("requestBody", {}).get("content", {})
                if "application/json" in content:
                    options["json"] = _sample(content["application/json"].get("schema", {}), api)
                elif "multipart/form-data" in content:
                    options["files"] = {"file": ("a.txt", b"hello", "text/plain")}
                elif method != "get":
                    options["json"] = {}
                response = await client.request(
                    method.upper(),
                    re.sub(r"\{([^}]+)\}", fill, path),
                    params={
                        parameter["name"]: _sample(parameter.get("schema", {}), api)
                        for parameter in operation.get("parameters", [])
                        if parameter["in"] == "query" and parameter.get("required")
                    },
                    headers=bearer,
                    **options,
                )
                if response.status_code != expected[name]:
                    wrong.append((name, method.upper(), path, response.status_code, expected[name]))
    assert answered == expected.keys()
    assert not wrong, wrong


async def test_who_is_asking_is_settled_before_what_they_sent(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """SpaceMembershipMiddleware (Program.cs:112) ran before a body was bound: a stranger to the
    space was answered 404 and a member without the role 403 (404 where the operation is hidden),
    whatever the body held. Only someone who was let in heard that their body was wrong."""
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(f"{uuid4()}@example.test", "A", secrets.token_urlsafe(24))
    member, stranger = [
        await accounts._create(
            f"{uuid4()}@example.test", "C", secrets.token_urlsafe(24), first=False, terms=None
        )
        for _ in range(2)
    ]
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    admin_only = json.loads((_REFERENCE / "admin_operations.json").read_bytes())
    names = {
        (method, _shape(row["path"])): row["name"]
        for row in json.loads((_REFERENCE / "contracts.json").read_bytes())
        for method in row["methods"] or []
    }

    def bearer(identity: Any) -> dict[str, str]:
        return {
            "Authorization": "Bearer " + tickets.issue("access", identity),
            "Content-Type": "application/json",
        }

    def fill(match: re.Match[str]) -> str:
        if match.group(1) == "number":
            return "1"
        return str(space if match.group(1).split(":")[0] == "space_id" else uuid4())

    wrong = []
    checked = admins = 0
    before = await database.fetchval("SELECT count(*) FROM audit_log")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        for path, item in sorted(app.openapi()["paths"].items()):
            if not path.startswith("/api/spaces/{space_id}/"):
                continue
            for method, operation in sorted(item.items()):
                if "requestBody" not in operation:
                    continue
                name = names[method.upper(), _shape(path)]
                url = re.sub(r"\{([^}]+)\}", fill, path)
                checked += 1
                admins += name in admin_only
                for who, identity, expected in (
                    ("stranger", stranger, 404),
                    ("member", member, admin_only.get(name)),
                    ("owner", owner, 404 if name == "EditBoardCard" else 400),
                ):
                    for body in (b"{", b"[1]"):
                        if expected is None:
                            continue
                        response = await client.request(
                            method.upper(), url, content=body, headers=bearer(identity)
                        )
                        if response.status_code != expected:
                            wrong.append((who, name, body, response.status_code, expected))
        assert (checked, admins) == (146, 82)
    assert not wrong, wrong
    # Nothing a refused or invalid request tried was kept.
    assert await database.fetchval("SELECT count(*) FROM audit_log") == before
