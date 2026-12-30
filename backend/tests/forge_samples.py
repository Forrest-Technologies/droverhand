import hmac
import json
from pathlib import Path
from typing import Any


def pull() -> dict[str, Any]:
    return dict(
        json.loads((Path(__file__).parent / "fixtures/adapters/forge/pull.json").read_bytes())
    )


def signed(secret: str, body: bytes) -> dict[str, str]:
    return {"x-hub-signature-256": "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()}
