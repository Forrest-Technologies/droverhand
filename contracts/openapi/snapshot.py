"""Normalize a local development export, detect unexpected v1 removals, and compare with the reviewed HTTP contract."""
import argparse
import json
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("v1.json")
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
REQUIRED_ROUTES = ("/api/sign-in", "/api/setup", "/api/spaces/{spaceId}")


def canonical(document):
    if not document["openapi"].startswith("3.") or not document["info"]["version"].startswith("1."):
        raise ValueError("Expected OpenAPI 3 and API contract major 1")
    for route in REQUIRED_ROUTES:
        if route not in document["paths"]:
            raise ValueError(f"Missing required route {route}")
    # The origin belongs to the user's deployment. Preserve order in all arrays.
    normalized = dict(document)
    normalized.pop("servers", None)
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _schema_refs(node):
    found = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.split("/")[-1])
        for value in node.values():
            found |= _schema_refs(value)
    elif isinstance(node, list):
        for value in node:
            found |= _schema_refs(value)
    return found


def _transitive_schemas(schemas, roots):
    seen = set(roots)
    stack = list(roots)
    while stack:
        current = stack.pop()
        for target in _schema_refs(schemas.get(current, {})):
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return seen


def _schema_types(schema):
    if not isinstance(schema, dict):
        return set()
    if "$ref" in schema:
        return {f"$ref:{schema['$ref']}"}
    if "oneOf" in schema:
        types = set()
        for option in schema["oneOf"]:
            types |= _schema_types(option)
        return types
    raw = schema.get("type")
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return set(raw)
    return set()


def _parameters_by_key(container):
    params = {}
    for entry in container.get("parameters", []):
        if isinstance(entry, dict) and "in" in entry and "name" in entry:
            params[(entry["in"], entry["name"])] = entry
    return params


def detect_removals(baseline, candidate):
    """Return breaking v1 removals or incompatibilities between baseline and candidate documents."""
    issues = []
    base_paths = baseline.get("paths", {})
    cand_paths = candidate.get("paths", {})

    for path in sorted(base_paths):
        if path not in cand_paths:
            issues.append(f"Removed path {path}")
            continue
        base_item = base_paths[path]
        cand_item = cand_paths[path]
        base_item_params = _parameters_by_key(base_item)
        cand_item_params = _parameters_by_key(cand_item)

        for method in HTTP_METHODS:
            if method not in base_item:
                continue
            label = f"{method.upper()} {path}"
            if method not in cand_item:
                issues.append(f"Removed operation {label}")
                continue
            base_op = base_item[method]
            cand_op = cand_item[method]

            base_op_id = base_op.get("operationId")
            cand_op_id = cand_op.get("operationId")
            if base_op_id and cand_op_id != base_op_id:
                issues.append(f"Removed or renamed operationId {base_op_id} on {label} (now {cand_op_id!r})")

            base_params = {**base_item_params, **_parameters_by_key(base_op)}
            cand_params = {**cand_item_params, **_parameters_by_key(cand_op)}
            for key in sorted(base_params):
                location, name = key
                if key not in cand_params:
                    issues.append(f"Removed {location} parameter '{name}' on {label}")
                    continue
                if not base_params[key].get("required", False) and cand_params[key].get("required", False):
                    issues.append(f"Parameter '{name}' ({location}) became required on {label}")
                base_ptypes = _schema_types(base_params[key].get("schema", {}))
                cand_ptypes = _schema_types(cand_params[key].get("schema", {}))
                if base_ptypes and cand_ptypes and not base_ptypes.issubset(cand_ptypes):
                    issues.append(
                        f"Narrowed parameter '{name}' ({location}) type on {label}: "
                        f"{sorted(base_ptypes)} -> {sorted(cand_ptypes)}"
                    )
            for key in sorted(set(cand_params) - set(base_params)):
                location, name = key
                if cand_params[key].get("required", False):
                    issues.append(f"Added required {location} parameter '{name}' on {label}")

            base_body = base_op.get("requestBody")
            cand_body = cand_op.get("requestBody")
            if base_body is None and isinstance(cand_body, dict) and cand_body.get("required", False):
                issues.append(f"Added required requestBody on {label}")
            elif isinstance(base_body, dict):
                if cand_body is None:
                    issues.append(f"Removed requestBody on {label}")
                else:
                    if not base_body.get("required", False) and cand_body.get("required", False):
                        issues.append(f"requestBody became required on {label}")
                    base_media = base_body.get("content", {})
                    cand_media = cand_body.get("content", {})
                    for media_type in sorted(base_media):
                        if media_type not in cand_media:
                            issues.append(f"Removed request media type '{media_type}' on {label}")

            base_responses = base_op.get("responses", {})
            cand_responses = cand_op.get("responses", {})
            for status in sorted(base_responses):
                if status not in cand_responses:
                    issues.append(f"Removed response status {status} on {label}")
                    continue
                base_content = base_responses[status].get("content", {})
                cand_content = cand_responses[status].get("content", {})
                for media_type in sorted(base_content):
                    if media_type not in cand_content:
                        issues.append(f"Removed response media type '{media_type}' for {status} on {label}")

    base_schemas = baseline.get("components", {}).get("schemas", {})
    cand_schemas = candidate.get("components", {}).get("schemas", {})

    request_roots = set()
    response_roots = set()
    for item in base_paths.values():
        if not isinstance(item, dict):
            continue
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            if "requestBody" in op:
                request_roots |= _schema_refs(op["requestBody"])
            for resp in op.get("responses", {}).values():
                response_roots |= _schema_refs(resp)
    request_schemas = _transitive_schemas(base_schemas, request_roots)
    response_schemas = _transitive_schemas(base_schemas, response_roots)

    for name in sorted(base_schemas):
        if name not in cand_schemas:
            issues.append(f"Removed component schema {name}")
            continue
        base_schema = base_schemas[name]
        cand_schema = cand_schemas[name]
        base_props = base_schema.get("properties", {})
        cand_props = cand_schema.get("properties", {})
        for prop in sorted(base_props):
            if prop not in cand_props:
                issues.append(f"Removed property {name}.{prop}")
                continue
            base_types = _schema_types(base_props[prop])
            cand_types = _schema_types(cand_props[prop])
            if base_types != cand_types:
                issues.append(
                    f"Changed property type {name}.{prop}: {sorted(base_types)} -> {sorted(cand_types)}"
                )

        base_required = set(base_schema.get("required", []))
        cand_required = set(cand_schema.get("required", []))
        if name in request_schemas:
            for added_req in sorted(cand_required - base_required):
                issues.append(f"Added required request property {name}.{added_req}")
        if name in response_schemas:
            for dropped_req in sorted((base_required - cand_required) & set(cand_props)):
                issues.append(f"Dropped required guarantee on response property {name}.{dropped_req}")

    return issues


def summarize_drift(baseline, candidate):
    """Summarize non-removal additions or metadata drift for review output."""
    notes = []
    base_paths = baseline.get("paths", {})
    cand_paths = candidate.get("paths", {})
    for path in sorted(set(cand_paths) - set(base_paths)):
        notes.append(f"Added path {path}")
    for path in sorted(set(cand_paths) & set(base_paths)):
        for method in HTTP_METHODS:
            if method in cand_paths[path] and method not in base_paths[path]:
                notes.append(f"Added operation {method.upper()} {path}")
            elif method in cand_paths[path] and method in base_paths[path]:
                if cand_paths[path][method] != base_paths[path][method]:
                    notes.append(f"Modified operation {method.upper()} {path}")
    base_schemas = baseline.get("components", {}).get("schemas", {})
    cand_schemas = candidate.get("components", {}).get("schemas", {})
    for name in sorted(set(cand_schemas) - set(base_schemas)):
        notes.append(f"Added component schema {name}")
    for name in sorted(set(cand_schemas) & set(base_schemas)):
        if cand_schemas[name] != base_schemas[name]:
            notes.append(f"Modified component schema {name}")
    if baseline.get("openapi") != candidate.get("openapi"):
        notes.append(f"Changed OpenAPI dialect version: {baseline.get('openapi')} -> {candidate.get('openapi')}")
    if baseline.get("info") != candidate.get("info"):
        notes.append(f"Changed info metadata: {baseline.get('info')} -> {candidate.get('info')}")
    if baseline.get("tags") != candidate.get("tags"):
        notes.append("Changed top-level tags array")
    return notes


def compare_export(candidate, baseline_path=SNAPSHOT):
    """Validate candidate against baseline_path. Raises ValueError on invalid format and returns (removals, drift_notes, matches)."""
    expected_bytes = baseline_path.read_bytes()
    baseline = json.loads(expected_bytes)
    result = canonical(candidate)
    removals = detect_removals(baseline, candidate)
    matches = expected_bytes == result.encode("utf-8") and not removals
    drift = [] if matches else summarize_drift(baseline, candidate)
    return removals, drift, matches


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--write", action="store_true", help="Replace v1.json for review")
    parser.add_argument(
        "--allow-breaking",
        action="store_true",
        help="Permit writing a breaking change to v1.json (normally requires a v2 contract instead)",
    )
    args = parser.parse_args(argv)
    candidate = json.loads(args.export.read_text(encoding="utf-8"))
    result = canonical(candidate)
    baseline = json.loads(SNAPSHOT.read_bytes()) if SNAPSHOT.exists() else None
    removals = detect_removals(baseline, candidate) if baseline is not None else []

    if args.write:
        if removals and not args.allow_breaking:
            joined = "\n".join(f"  - {item}" for item in removals[:25])
            raise SystemExit(
                "Refusing to overwrite v1.json with breaking removals or stricter requirements "
                "(keep v1 supported and propose v2, or pass --allow-breaking if coordinated):\n" + joined
            )
        SNAPSHOT.write_bytes(result.encode("utf-8"))
        return

    if removals:
        joined = "\n".join(f"  - {item}" for item in removals[:25])
        raise SystemExit(
            "Unexpected OpenAPI v1 removal or breaking change detected:\n"
            + joined
            + "\nKeep v1 compatible and review with client and server owners."
        )

    if SNAPSHOT.read_bytes() != result.encode("utf-8"):
        drift = summarize_drift(baseline, candidate) if baseline is not None else []
        details = ("\n" + "\n".join(f"  - {item}" for item in drift[:25])) if drift else ""
        raise SystemExit(
            "OpenAPI drift. Review the server change and regenerate v1.json if intended." + details
        )


if __name__ == "__main__":
    main()
