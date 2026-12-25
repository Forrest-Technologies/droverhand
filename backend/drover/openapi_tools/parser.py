"""Read an OpenAPI 3 document into operations a person can pick. External references are not fetched."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import yaml

_NAME = re.compile(r"[^A-Za-z0-9_-]+")
_METHODS = ("get", "head", "post", "put", "patch", "delete")
_MAX_DEPTH = 32


class DocumentProblem(ValueError):
    """The document cannot become tools."""


@dataclass(frozen=True, slots=True)
class Operation:
    key: str
    name: str
    method: str
    path: str
    summary: str
    description: str
    input_schema: dict[str, object]
    claims_read_only: bool
    supported: bool
    problem: str | None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    title: str
    servers: tuple[str, ...]
    operations: tuple[Operation, ...]
    header_name: str | None


def parse_document(text: str, *, limit: int) -> ParsedDocument:
    raw = text.encode()
    if len(raw) > limit:
        raise DocumentProblem(f"This description is larger than {limit} bytes.")
    payload = _load(text)
    if not isinstance(payload, dict):
        raise DocumentProblem("This is not an OpenAPI description.")
    if "swagger" in payload and str(payload.get("swagger", "")).startswith("2"):
        raise DocumentProblem(
            "This is a version 2 description. Convert it to OpenAPI 3 and try again."
        )
    version = str(payload.get("openapi", ""))
    if not version.startswith("3."):
        raise DocumentProblem("This is not an OpenAPI 3 description.")
    _depth(payload, 0)
    servers = tuple(
        item["url"]
        for item in payload.get("servers", [])
        if isinstance(item, dict) and isinstance(item.get("url"), str) and _absolute(item["url"])
    )
    info = payload.get("info")
    raw_title = info.get("title") if isinstance(info, dict) else None
    title = raw_title if isinstance(raw_title, str) else ""
    operations: list[Operation] = []
    used: set[str] = set()
    paths = payload.get("paths")
    if not isinstance(paths, dict):
        raise DocumentProblem("This description names no operations.")
    for path, item in paths.items():
        if not isinstance(path, str) or not isinstance(item, dict):
            continue
        if _has_external(item, payload, set()):
            for method in _METHODS:
                if isinstance(item.get(method), dict):
                    operations.append(
                        _unsupported(
                            path,
                            method,
                            item[method],
                            used,
                            "This path refers to another document.",
                        )
                    )
            continue
        for method in _METHODS:
            raw_op = item.get(method)
            if not isinstance(raw_op, dict):
                continue
            operations.append(_operation(path, method, raw_op, item, payload, used))
    return ParsedDocument(title.strip()[:200], servers, tuple(operations), _header_name(payload))


def _load(text: str) -> object:
    stripped = text.lstrip()
    try:
        if stripped.startswith(("{", "[")):
            return json.loads(text)
        loaded = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as failure:
        raise DocumentProblem("This description could not be read.") from failure
    return loaded


def _depth(value: object, depth: int) -> None:
    if depth > _MAX_DEPTH:
        raise DocumentProblem("This description is nested too deeply.")
    if isinstance(value, dict):
        for item in value.values():
            _depth(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _depth(item, depth + 1)


def _absolute(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def _unsupported(
    path: str, method: str, raw: dict[str, Any], used: set[str], problem: str
) -> Operation:
    key = f"{method.upper()} {path}"
    name = _tool_name(raw.get("operationId"), method, path, used)
    raw_summary = raw.get("summary")
    summary = raw_summary if isinstance(raw_summary, str) else ""
    return Operation(
        key,
        name,
        method.upper(),
        path,
        summary[:200],
        (summary or key)[:8000],
        {"type": "object", "properties": {}},
        method in {"get", "head"},
        False,
        problem,
    )


def _operation(
    path: str,
    method: str,
    raw: dict[str, Any],
    path_item: dict[str, Any],
    document: dict[str, Any],
    used: set[str],
) -> Operation:
    key = f"{method.upper()} {path}"
    problem = None
    supported = True
    if _has_external(raw, document, set()) or _has_external(
        path_item.get("parameters"), document, set()
    ):
        supported = False
        problem = "This operation refers to another document."
    body = raw.get("requestBody")
    if isinstance(body, dict) and not _json_body(body, document):
        supported = False
        problem = problem or "This operation does not take a JSON body."
    name = _tool_name(raw.get("operationId"), method, path, used)
    raw_summary = raw.get("summary")
    summary = raw_summary if isinstance(raw_summary, str) else ""
    raw_description = raw.get("description")
    description = raw_description if isinstance(raw_description, str) else summary
    return Operation(
        key,
        name,
        method.upper(),
        path,
        summary[:200],
        (description or summary or key)[:8000],
        _schema(path, method, raw, path_item, document),
        method in {"get", "head"},
        supported,
        problem,
    )


def _tool_name(operation_id: object, method: str, path: str, used: set[str]) -> str:
    base = (
        operation_id
        if isinstance(operation_id, str) and operation_id.strip()
        else f"{method}_{path}"
    )
    cleaned = _NAME.sub("_", base).strip("_")[:64] or "operation"
    name = cleaned
    n = 2
    while name in used:
        suffix = f"_{n}"
        name = cleaned[: 64 - len(suffix)] + suffix
        n += 1
    used.add(name)
    return name


def _schema(
    path: str,
    method: str,
    raw: dict[str, Any],
    path_item: dict[str, Any],
    document: dict[str, Any],
) -> dict[str, object]:
    del path, method
    properties: dict[str, object] = {"path": {}, "query": {}, "headers": {}, "body": {}}
    path_props: dict[str, object] = {}
    query_props: dict[str, object] = {}
    header_props: dict[str, object] = {}
    for item in list(raw.get("parameters") or []) + list(path_item.get("parameters") or []):
        resolved = _resolve(item, document)
        if not isinstance(resolved, dict) or not isinstance(resolved.get("name"), str):
            continue
        schema = (
            resolved.get("schema")
            if isinstance(resolved.get("schema"), dict)
            else {"type": "string"}
        )
        where = resolved.get("in")
        if where == "path":
            path_props[resolved["name"]] = schema
        elif where == "query":
            query_props[resolved["name"]] = schema
        elif where == "header":
            header_props[resolved["name"]] = schema
    properties["path"] = {"type": "object", "properties": path_props}
    properties["query"] = {"type": "object", "properties": query_props}
    properties["headers"] = {"type": "object", "properties": header_props}
    body = _resolve(raw.get("requestBody"), document)
    if isinstance(body, dict):
        content = body.get("content")
        if isinstance(content, dict) and isinstance(content.get("application/json"), dict):
            schema = content["application/json"].get("schema")
            resolved_schema = _resolve(schema, document) if isinstance(schema, dict) else schema
            properties["body"] = (
                resolved_schema if isinstance(resolved_schema, dict) else {"type": "object"}
            )
    return {"type": "object", "properties": properties}


def _json_body(body: dict[str, Any], document: dict[str, Any]) -> bool:
    resolved = _resolve(body, document)
    if not isinstance(resolved, dict):
        return False
    content = resolved.get("content")
    return isinstance(content, dict) and "application/json" in content


def _resolve(value: object, document: dict[str, Any]) -> object:
    if not isinstance(value, dict) or "$ref" not in value:
        return value
    ref = value.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return value
    current: object = document
    for part in ref[2:].split("/"):
        token = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or token not in current:
            return value
        current = current[token]
    return current


def _has_external(value: object, document: dict[str, Any], seen: set[str]) -> bool:
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str):
            if not ref.startswith("#/"):
                return True
            if ref in seen:
                return False
            seen.add(ref)
            resolved = _resolve(value, document)
            if resolved is value:
                return True
            return _has_external(resolved, document, seen)
        return any(_has_external(item, document, seen) for item in value.values())
    if isinstance(value, list):
        return any(_has_external(item, document, seen) for item in value)
    return False


def _header_name(document: dict[str, Any]) -> str | None:
    components = document.get("components")
    schemes = components.get("securitySchemes") if isinstance(components, dict) else None
    if not isinstance(schemes, dict):
        return None
    for item in schemes.values():
        resolved = _resolve(item, document)
        if (
            isinstance(resolved, dict)
            and resolved.get("type") == "apiKey"
            and resolved.get("in") == "header"
        ):
            name = resolved.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
        if isinstance(resolved, dict) and resolved.get("type") == "http":
            return "Authorization"
    return None
