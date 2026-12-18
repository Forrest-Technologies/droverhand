"""Compare mapped method and path shapes. A match alone never proves behavior."""

import json
import re
import secrets
from pathlib import Path
from unittest.mock import create_autospec

from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault


def shape(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", "{}", path.rstrip("/"))


def test_registration_inventory() -> None:
    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(db, Tickets([Fernet.generate_key()]), vault=Vault([secrets.token_bytes(32)]))
    paths = app.openapi()["paths"]
    # Boundary strips trailing slashes before matching, so every API method must
    # have a directly reachable registration even if it also declares an alias.
    for path, operations in paths.items():
        if path.startswith("/api/") and path.endswith("/"):
            assert operations.keys() <= paths.get(path[:-1], {}).keys(), path
    implementation = {
        (method.upper(), shape(path))
        for path, item in paths.items()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete", "head", "options"}
    }
    reference = json.loads(
        (Path(__file__).parents[1] / "reference" / "contracts.json").read_bytes()
    )
    required = {
        (method, shape(row["path"])): row["name"]
        for row in reference
        for method in row["methods"] or []
    }
    missing = sorted(required.keys() - implementation)
    extra = sorted(
        implementation
        - required.keys()
        - {("GET", "/preview/file"), ("GET", "/health/live"), ("GET", "/health/ready")}
    )
    print(f"{len(required) - len(missing)}/{len(required)} server route shapes registered")
    for key in missing:
        print("Missing", *key, required[key] or "")
    assert not extra, extra
    assert not missing


def test_request_contracts() -> None:
    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(db, Tickets([Fernet.generate_key()]), vault=Vault([secrets.token_bytes(32)]))
    api = app.openapi()
    operations = {
        (m.upper(), shape(p)): op for p, verbs in api["paths"].items() for m, op in verbs.items()
    }
    source = Path(__file__).parents[1] / "reference"
    schemas = json.loads((source / "schemas.json").read_bytes())
    missing = []
    checked = 0
    queries = 0
    for route in json.loads((source / "contracts.json").read_bytes()):
        for method in route["methods"] or []:
            op = operations[method, shape(route["path"])]
            qs = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
            expected_qs = {p["name"] for p in route["parameters"]}
            queries += bool(expected_qs)
            assert qs == expected_qs, (method, route["path"], qs, expected_qs)
        if not route["request"]:
            continue
        expected = schemas[route["request"]]
        if not isinstance(expected, dict) or "properties" not in expected:
            continue
        for method in route["methods"]:
            operation = operations[method, shape(route["path"])]
            data = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
            )
            if "anyOf" in data:
                data = data["anyOf"][0]
            if "$ref" in data:
                data = api["components"]["schemas"][data["$ref"].split("/")[-1]]
            checked += 1
            # The reference exporter also marks nullable constructor parameters
            # required. ASP.NET accepts omissions unless explicitly configured.
            assert set(data.get("required", [])) <= set(expected.get("required", [])), route["path"]
            actual = set(data.get("properties", {}))
            required = set(expected["properties"])
            if actual != required:
                missing.append(
                    (route["path"], sorted(required - actual), sorted(actual - required))
                )
    assert (checked, queries) == (109, 25)
    for item in missing:
        print(item)
    assert not missing
