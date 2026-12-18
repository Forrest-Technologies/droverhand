"""Check successful ASGI exchanges against exported ASP.NET endpoint metadata."""

import json
import re
from pathlib import Path
from typing import Any

import httpx

# Store only registration templates and numeric results. Request paths, payloads,
# credentials and query values must never enter the coverage artifact.
OBSERVED: dict[tuple[str, str], set[int]] = {}
REFERENCE = Path(__file__).parents[1] / "reference"
SCHEMAS = json.loads((REFERENCE / "schemas.json").read_bytes())
ROUTES = [
    (method, re.compile(re.sub(r"\{[^}]+\}", "[^/]+", row["path"].rstrip("/"))), row)
    for row in sorted(
        json.loads((REFERENCE / "contracts.json").read_bytes()), key=lambda r: r["path"].count("{")
    )
    for method in row["methods"] or []
]


def compare(
    root: dict[str, Any], schema: Any, value: object, path: str, *, request: bool = False
) -> None:
    if not isinstance(schema, dict):
        return
    if "$ref" in schema:
        ref_parts = schema["$ref"].split("/")[1:]
        schema = root
        # Nested reference paths point within the exported DTO.
        for part in ref_parts:
            schema = schema[part]
    types = schema.get("type")
    if types:
        kind = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
            list: "array",
            dict: "object",
            type(None): "null",
        }[type(value)]
        assert kind in types or (kind == "integer" and "number" in types), (
            f"{path} expected {types}, got {kind}"
        )
    if isinstance(value, list):
        for item in value:
            compare(root, schema.get("items"), item, path + "[]", request=request)
    if isinstance(value, dict) and "properties" in schema:
        properties = schema["properties"]
        extra = value.keys() - properties.keys()
        missing = set() if request else set(schema.get("required", [])) - value.keys()
        assert not extra and not missing, f"{path} unexpected {extra}, missing {missing}"
        for field, child in value.items():
            compare(root, properties[field], child, path + "." + field, request=request)


def verify(response: httpx.Response) -> None:
    req = response.request
    for method, pattern, contract in ROUTES:
        if method != req.method or not pattern.fullmatch(req.url.path.rstrip("/")):
            continue
        OBSERVED.setdefault((method, contract["path"]), set()).add(response.status_code)
        if not response.is_success:
            return
        if (
            contract["request"]
            and req.headers.get("content-type", "").startswith("application/json")
            and req.content
        ):
            schema = SCHEMAS[contract["request"]]
            compare(
                schema, schema, json.loads(req.content), contract["name"] + " request", request=True
            )
        codes = {
            item["statusCode"] for item in contract["responses"] if 200 <= item["statusCode"] < 300
        }
        assert not codes or response.status_code in codes, (
            f"{contract['name']} expected {codes} got {response.status_code}"
        )
        if not response.headers.get("content-type", "").startswith("application/json"):
            return
        for result in contract["responses"]:
            if result["statusCode"] == response.status_code and result["schema"]:
                schema = SCHEMAS[result["schema"]]
                compare(schema, schema, response.json(), contract["name"] or contract["path"])
                return
        return


def write_report(path: Path) -> None:
    data = [
        {
            "method": method,
            "route": contract["path"],
            "statuses": sorted(OBSERVED.get((method, contract["path"]), set())),
        }
        for method, _, contract in ROUTES
    ]
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
