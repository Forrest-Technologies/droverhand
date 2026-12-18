"""Compare mapped method and path shapes. A match alone never proves behavior."""

import json
import os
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
    if os.getenv("DROVER_REQUIRE_ALL_ROUTES") == "1":
        assert not missing
