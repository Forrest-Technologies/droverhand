"""Keep the space identifier and operation names that route-shape checks discard."""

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

_BACKEND = Path(__file__).resolve().parents[1]
_PREFIX = "/api/spaces/"
_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def _key(method: str, path: str, space_parameter: str) -> tuple[str, str]:
    space, _, suffix = path.removeprefix(_PREFIX).partition("/")
    assert space == space_parameter, (method, path)
    return method.upper(), re.sub(r"\{[^{}]+\}", "{}", suffix.rstrip("/"))


def test_space_operations_keep_their_identity_and_required_uuid_binding() -> None:
    reference = json.loads((_BACKEND / "reference/contracts.json").read_bytes())
    expected = {
        _key(method, row["path"], "{spaceId:guid}"): row["name"]
        for row in reference
        if row["path"].startswith(_PREFIX)
        for method in row["methods"] or []
    }
    contract = json.loads((_BACKEND.parent / "contracts/openapi/v1.json").read_bytes())
    published = {
        _key(method, path, "{spaceId}"): operation["operationId"]
        for path, item in contract["paths"].items()
        if path.startswith(_PREFIX)
        for method, operation in item.items()
        if method in _METHODS
    }
    assert expected
    assert published == expected

    db = create_autospec(DatabasePool, instance=True, spec_set=True)
    app = create_app(db, Tickets([Fernet.generate_key()]), vault=Vault([secrets.token_bytes(32)]))
    registered = set()
    for path, item in app.openapi()["paths"].items():
        if not path.startswith(_PREFIX):
            continue
        for method, operation in item.items():
            if method not in _METHODS:
                continue
            key = _key(method, path, "{space_id}")
            registered.add(key)
            bindings = [p for p in operation.get("parameters", []) if p["name"] == "space_id"]
            assert len(bindings) == 1, key
            binding = bindings[0]
            assert binding["in"] == "path" and binding["required"] is True, key
            schema = binding["schema"]
            assert schema["type"] == "string" and schema["format"] == "uuid", key
    assert registered == published.keys()
