"""Validate the OpenAPI 3.2.0 dialect of v1.json, audit schema gaps, and verify strict TypeScript generation."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

try:
    from .snapshot import HTTP_METHODS, SNAPSHOT
except ImportError:
    from snapshot import HTTP_METHODS, SNAPSHOT

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TSC = REPO_ROOT / "client" / "node_modules" / ".bin" / "tsc"

ALLOWED_TOP_KEYS = {"openapi", "info", "servers", "paths", "components", "tags"}
ALLOWED_INFO_KEYS = {"title", "version", "description", "summary"}
ALLOWED_TAG_KEYS = {"name", "description"}
ALLOWED_PATH_ITEM_KEYS = set(HTTP_METHODS) | {"parameters", "summary", "description"}
ALLOWED_OPERATION_KEYS = {"operationId", "summary", "description", "tags", "parameters", "requestBody", "responses", "deprecated"}
ALLOWED_PARAMETER_KEYS = {"name", "in", "required", "description", "deprecated", "schema"}
ALLOWED_PARAMETER_LOCATIONS = {"path", "query", "header", "cookie"}
ALLOWED_REQUEST_BODY_KEYS = {"description", "required", "content"}
ALLOWED_RESPONSE_KEYS = {"description", "content", "headers"}
ALLOWED_MEDIA_KEYS = {"schema"}
ALLOWED_COMPONENTS_KEYS = {"schemas"}
ALLOWED_SCHEMA_KEYS = {
    "$ref",
    "additionalProperties",
    "default",
    "description",
    "enum",
    "format",
    "items",
    "oneOf",
    "pattern",
    "properties",
    "required",
    "title",
    "writeOnly",
    "type",
}
PRIMITIVE_TYPES = {"string", "integer", "number", "boolean", "array", "object", "null"}
NUMERIC_FORMATS = {"int32", "int64", "float", "double", "decimal"}
OPENAPI_32_EXCLUSIVE_KEYS = {"additionalOperations", "itemSchema", "querystring", "$self", "mediaTypes"}
PLACEHOLDER_RE = re.compile(r"\{([^}:]+)(?::[^}]+)?\}")
IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _is_numeric_string_union(schema, non_null_types):
    return (
        non_null_types in ({"integer", "string"}, {"number", "string"})
        and (schema.get("format") in NUMERIC_FORMATS or "pattern" in schema)
    )


def inspect_dialect(document):
    """Validate that document uses only verified OpenAPI 3.2 / JSON Schema 2020-12 constructs."""
    if not isinstance(document, dict):
        raise ValueError("OpenAPI document must be a JSON object")
    version = document.get("openapi")
    if not isinstance(version, str) or not (version.startswith("3.2.") or version.startswith("3.1.")):
        raise ValueError(f"Unsupported OpenAPI dialect version: {version!r}")
    info = document.get("info")
    if not isinstance(info, dict) or not str(info.get("version", "")).startswith("1."):
        raise ValueError("Expected info.version major 1")

    unknown_top = set(document) - ALLOWED_TOP_KEYS
    if unknown_top:
        raise ValueError(f"Unsupported top-level OpenAPI keys: {sorted(unknown_top)}")
    unknown_info = set(info) - ALLOWED_INFO_KEYS
    if unknown_info:
        raise ValueError(f"Unsupported info keys: {sorted(unknown_info)}")

    for tag in document.get("tags", []):
        if not isinstance(tag, dict):
            raise ValueError("Tag entry must be an object")
        # OpenAPI 3.2 adds hierarchical tag 'parent' and 'kind'; fail closed until explicitly supported.
        extra_tag = set(tag) - ALLOWED_TAG_KEYS
        if extra_tag:
            raise ValueError(f"Unsupported OpenAPI 3.2 tag keys {sorted(extra_tag)} on tag {tag.get('name')!r}")

    components = document.get("components", {})
    if not isinstance(components, dict):
        raise ValueError("components must be an object")
    extra_comp = set(components) - ALLOWED_COMPONENTS_KEYS
    if extra_comp:
        raise ValueError(f"Unsupported components sections: {sorted(extra_comp)}")
    schemas = components.get("schemas", {})
    if not isinstance(schemas, dict):
        raise ValueError("components.schemas must be an object")

    stats = {
        "openapi": version,
        "path_count": len(document.get("paths", {})),
        "operation_count": 0,
        "schema_count": len(schemas),
        "type_arrays": 0,
        "numeric_string_unions": 0,
        "nullable_oneof_refs": 0,
        "ref_siblings": 0,
        "empty_schemas": 0,
    }

    def validate_schema(schema, location):
        if not isinstance(schema, dict):
            raise ValueError(f"Schema at {location} must be an object")
        overlap_32 = set(schema) & OPENAPI_32_EXCLUSIVE_KEYS
        if overlap_32:
            raise ValueError(f"Unverified OpenAPI 3.2 schema keyword {sorted(overlap_32)} at {location}")
        extra_keys = set(schema) - ALLOWED_SCHEMA_KEYS
        if extra_keys:
            raise ValueError(f"Unsupported JSON Schema keywords {sorted(extra_keys)} at {location}")

        if not schema or (set(schema) - {"description", "title"} == set()):
            stats["empty_schemas"] += 1
            return

        if "$ref" in schema:
            ref = schema["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#/components/schemas/"):
                raise ValueError(f"Unsupported $ref {ref!r} at {location}")
            target = ref.split("/")[-1]
            if target not in schemas:
                raise ValueError(f"Unresolved $ref {ref!r} at {location}")
            siblings = set(schema) - {"$ref"}
            if siblings:
                if not siblings.issubset({"description", "default"}):
                    raise ValueError(f"Unsupported $ref sibling keywords {sorted(siblings)} at {location}")
                stats["ref_siblings"] += 1
            return

        if "oneOf" in schema:
            options = schema["oneOf"]
            if not isinstance(options, list) or len(options) < 2:
                raise ValueError(f"oneOf at {location} must contain at least two branches")
            for idx, branch in enumerate(options):
                validate_schema(branch, f"{location}.oneOf[{idx}]")
            non_null = [b for b in options if b.get("type") != "null"]
            has_null = any(b.get("type") == "null" for b in options)
            if has_null and len(non_null) == 1 and "$ref" in non_null[0]:
                stats["nullable_oneof_refs"] += 1
            return

        raw_type = schema.get("type")
        if isinstance(raw_type, str):
            if raw_type not in PRIMITIVE_TYPES:
                raise ValueError(f"Invalid schema type {raw_type!r} at {location}")
            types = {raw_type}
        elif isinstance(raw_type, list):
            if not raw_type or len(set(raw_type)) != len(raw_type) or not set(raw_type).issubset(PRIMITIVE_TYPES):
                raise ValueError(f"Invalid schema type array {raw_type!r} at {location}")
            stats["type_arrays"] += 1
            types = set(raw_type)
            non_null = types - {"null"}
            if len(non_null) > 1:
                if _is_numeric_string_union(schema, non_null):
                    stats["numeric_string_unions"] += 1
                else:
                    raise ValueError(f"Unsupported multi-type union {raw_type!r} at {location}")
        elif "enum" in schema:
            types = set()
        else:
            raise ValueError(f"Schema at {location} has neither $ref, oneOf, enum, nor type")

        if "items" in schema:
            validate_schema(schema["items"], f"{location}.items")
        if "properties" in schema:
            props = schema["properties"]
            if not isinstance(props, dict):
                raise ValueError(f"properties at {location} must be an object")
            for prop_name, prop_schema in props.items():
                validate_schema(prop_schema, f"{location}.properties.{prop_name}")
        if "additionalProperties" in schema:
            add_props = schema["additionalProperties"]
            if not isinstance(add_props, bool):
                validate_schema(add_props, f"{location}.additionalProperties")

    for name, schema in schemas.items():
        validate_schema(schema, f"components.schemas.{name}")

    paths = document.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("paths must be an object")

    def validate_parameter(param, location):
        if not isinstance(param, dict):
            raise ValueError(f"Parameter at {location} must be an object")
        extra_param = set(param) - ALLOWED_PARAMETER_KEYS
        if extra_param:
            raise ValueError(f"Unsupported parameter keys {sorted(extra_param)} at {location}")
        where = param.get("in")
        # OpenAPI 3.2 introduces in: 'querystring'; fail closed unless explicitly handled.
        if where not in ALLOWED_PARAMETER_LOCATIONS:
            raise ValueError(f"Unsupported parameter location {where!r} at {location}")
        if not isinstance(param.get("name"), str) or not param["name"]:
            raise ValueError(f"Invalid parameter name at {location}")
        validate_schema(param.get("schema"), f"{location}.schema")

    def validate_media(media_map, location):
        if not isinstance(media_map, dict):
            raise ValueError(f"Media map at {location} must be an object")
        for media_type, media_obj in media_map.items():
            if not isinstance(media_obj, dict):
                raise ValueError(f"Media entry {media_type!r} at {location} must be an object")
            if "itemSchema" in media_obj:
                raise ValueError(f"Unverified OpenAPI 3.2 streaming itemSchema at {location}[{media_type!r}]")
            extra_media = set(media_obj) - ALLOWED_MEDIA_KEYS
            if extra_media:
                raise ValueError(f"Unsupported media keys {sorted(extra_media)} at {location}[{media_type!r}]")
            if "schema" in media_obj:
                validate_schema(media_obj["schema"], f"{location}[{media_type!r}].schema")

    for path, item in paths.items():
        if not isinstance(item, dict):
            raise ValueError(f"Path item {path} must be an object")
        if "additionalOperations" in item:
            raise ValueError(f"Unverified OpenAPI 3.2 additionalOperations on {path}")
        extra_item = set(item) - ALLOWED_PATH_ITEM_KEYS
        if extra_item:
            raise ValueError(f"Unsupported path-item keys {sorted(extra_item)} on {path}")
        for idx, param in enumerate(item.get("parameters", [])):
            validate_parameter(param, f"paths[{path!r}].parameters[{idx}]")

        for method in HTTP_METHODS:
            if method not in item:
                continue
            stats["operation_count"] += 1
            op = item[method]
            op_loc = f"{method.upper()} {path}"
            if not isinstance(op, dict):
                raise ValueError(f"Operation {op_loc} must be an object")
            extra_op = set(op) - ALLOWED_OPERATION_KEYS
            if extra_op:
                raise ValueError(f"Unsupported operation keys {sorted(extra_op)} on {op_loc}")
            for idx, param in enumerate(op.get("parameters", [])):
                validate_parameter(param, f"{op_loc}.parameters[{idx}]")
            if "requestBody" in op:
                body = op["requestBody"]
                if not isinstance(body, dict):
                    raise ValueError(f"requestBody on {op_loc} must be an object")
                extra_body = set(body) - ALLOWED_REQUEST_BODY_KEYS
                if extra_body:
                    raise ValueError(f"Unsupported requestBody keys {sorted(extra_body)} on {op_loc}")
                validate_media(body.get("content", {}), f"{op_loc}.requestBody.content")
            responses = op.get("responses")
            if not isinstance(responses, dict) or not responses:
                raise ValueError(f"Operation {op_loc} must declare responses")
            for status, resp in responses.items():
                if not isinstance(resp, dict):
                    raise ValueError(f"Response {status} on {op_loc} must be an object")
                extra_resp = set(resp) - ALLOWED_RESPONSE_KEYS
                if extra_resp:
                    raise ValueError(f"Unsupported response keys {sorted(extra_resp)} on {op_loc} -> {status}")
                if "content" in resp:
                    validate_media(resp["content"], f"{op_loc}.responses[{status!r}].content")

    return stats


def project_openapi_31(document):
    """Project a validated OpenAPI 3.2.0 export to 3.1.0 when zero 3.2-exclusive features are used."""
    inspect_dialect(document)
    projected = dict(document)
    projected["openapi"] = "3.1.0"
    projected.pop("servers", None)
    return projected


def audit_gaps(document):
    """Audit known metadata omissions in the server's Minimal API OpenAPI export."""
    unlisted_path_params = {}
    responses_without_schema = []
    mutations_without_request_body = []
    empty_schemas = []
    enum_count = 0

    for name, schema in sorted(document.get("components", {}).get("schemas", {}).items()):
        if not schema or (set(schema) - {"description", "title"} == set()):
            empty_schemas.append(name)
        if "enum" in schema:
            enum_count += 1
        for prop_schema in schema.get("properties", {}).values():
            if isinstance(prop_schema, dict) and "enum" in prop_schema:
                enum_count += 1

    for path, item in sorted(document.get("paths", {}).items()):
        placeholders = PLACEHOLDER_RE.findall(path)
        item_path_params = {
            p["name"] for p in item.get("parameters", []) if isinstance(p, dict) and p.get("in") == "path"
        }
        for method in HTTP_METHODS:
            if method not in item:
                continue
            op = item[method]
            op_id = op.get("operationId")
            declared = item_path_params | {
                p["name"] for p in op.get("parameters", []) if isinstance(p, dict) and p.get("in") == "path"
            }
            for placeholder in placeholders:
                if placeholder not in declared:
                    unlisted_path_params.setdefault(placeholder, []).append((method.upper(), path))
            if method in ("post", "put", "patch") and "requestBody" not in op:
                mutations_without_request_body.append((method.upper(), path, op_id))
            for status, resp in sorted(op.get("responses", {}).items()):
                if status == "200" and not resp.get("content"):
                    responses_without_schema.append((method.upper(), path, op_id))

    return {
        "unlisted_path_parameters": unlisted_path_params,
        "responses_200_without_schema": responses_without_schema,
        "mutations_without_request_body": mutations_without_request_body,
        "empty_component_schemas": empty_schemas,
        "has_security_schemes": bool(document.get("components", {}).get("securitySchemes")),
        "enum_count": enum_count,
    }


def _prop_key(name):
    return name if IDENT_RE.match(name) else json.dumps(name)


def _ts_type(schema, numeric_mode="wire", input_position=False):
    if not schema or (set(schema) - {"description", "title"} == set()):
        return "JsonValue"
    if "$ref" in schema:
        target = schema["$ref"].split("/")[-1]
        return f"Components['schemas'][{json.dumps(target)}]"
    if "oneOf" in schema:
        parts = []
        for branch in schema["oneOf"]:
            rendered = _ts_type(branch, numeric_mode=numeric_mode, input_position=input_position)
            if rendered not in parts:
                parts.append(rendered)
        return " | ".join(parts)
    if "enum" in schema:
        return " | ".join(json.dumps(v) for v in schema["enum"])

    raw_type = schema.get("type")
    types = [raw_type] if isinstance(raw_type, str) else list(raw_type)
    nullable = "null" in types
    non_null = [t for t in types if t != "null"]
    non_null_set = set(non_null)

    if len(non_null_set) > 1 and _is_numeric_string_union(schema, non_null_set):
        if numeric_mode == "literal" or input_position:
            base = "number | string"
        else:
            base = "number"
    else:
        mapped = []
        for entry in non_null:
            if entry == "string":
                mapped.append("string")
            elif entry in ("integer", "number"):
                mapped.append("number")
            elif entry == "boolean":
                mapped.append("boolean")
            elif entry == "array":
                item_ts = _ts_type(schema.get("items", {}), numeric_mode=numeric_mode, input_position=input_position)
                mapped.append(f"({item_ts})[]")
            elif entry == "object":
                mapped.append(_ts_object(schema, numeric_mode=numeric_mode, input_position=input_position))
        base = " | ".join(mapped) if mapped else "null"

    if nullable and base != "null":
        return f"{base} | null"
    return base


def _ts_object(schema, numeric_mode="wire", input_position=False):
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    add_props = schema.get("additionalProperties", None)

    prop_lines = []
    for name in sorted(props):
        optional = "" if name in required else "?"
        val_type = _ts_type(props[name], numeric_mode=numeric_mode, input_position=input_position)
        prop_lines.append(f"{_prop_key(name)}{optional}: {val_type}")

    if not prop_lines:
        if isinstance(add_props, dict):
            val_ts = _ts_type(add_props, numeric_mode=numeric_mode, input_position=input_position)
            return f"Record<string, {val_ts}>"
        if add_props is False:
            return "Record<string, never>"
        return "{ [key: string]: JsonValue }"

    object_literal = "{ " + "; ".join(prop_lines) + " }"
    if isinstance(add_props, dict):
        val_ts = _ts_type(add_props, numeric_mode=numeric_mode, input_position=input_position)
        return f"({object_literal} & Record<string, {val_ts}>)"
    return object_literal


def generate_typescript(document, numeric_mode="wire"):
    """Generate strict TypeScript declarations from the validated OpenAPI 3.2.0 contract."""
    if numeric_mode not in ("wire", "literal"):
        raise ValueError(f"Unsupported numeric_mode: {numeric_mode!r}")
    inspect_dialect(document)

    lines = [
        "// Generated offline from contracts/openapi/v1.json (OpenAPI 3.2.0). Do not edit by hand.",
        "export type JsonPrimitive = string | number | boolean | null;",
        "export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };",
        "",
        "export interface Components {",
        "  schemas: {",
    ]

    schemas = document.get("components", {}).get("schemas", {})
    for name in sorted(schemas):
        ts = _ts_type(schemas[name], numeric_mode=numeric_mode, input_position=False)
        lines.append(f"    {_prop_key(name)}: {ts};")

    lines.extend([
        "  };",
        "}",
        "",
        "export interface Operations {",
    ])

    path_entries = []
    for path in sorted(document.get("paths", {})):
        item = document["paths"][path]
        placeholders = PLACEHOLDER_RE.findall(path)
        item_params = item.get("parameters", [])
        method_lines = []

        for method in HTTP_METHODS:
            if method not in item:
                continue
            op = item[method]
            op_id = op.get("operationId") or f"{method}_{re.sub(r'[^A-Za-z0-9]+', '_', path).strip('_')}"
            merged_params = {}
            for param in list(item_params) + list(op.get("parameters", [])):
                merged_params[(param["in"], param["name"])] = param

            # Synthesize path parameters present in the URL template but omitted by server middleware binding.
            path_fields = []
            seen_path_names = set()
            for placeholder in placeholders:
                seen_path_names.add(placeholder)
                declared = merged_params.get(("path", placeholder))
                param_ts = (
                    _ts_type(declared["schema"], numeric_mode=numeric_mode, input_position=True)
                    if declared
                    else "string"
                )
                path_fields.append(f"{_prop_key(placeholder)}: {param_ts}")
            for (where, pname), param in sorted(merged_params.items()):
                if where == "path" and pname not in seen_path_names:
                    param_ts = _ts_type(param["schema"], numeric_mode=numeric_mode, input_position=True)
                    path_fields.append(f"{_prop_key(pname)}: {param_ts}")

            by_loc = {"query": [], "header": [], "cookie": []}
            for (where, pname), param in sorted(merged_params.items()):
                if where in by_loc:
                    optional = "" if param.get("required", False) else "?"
                    param_ts = _ts_type(param["schema"], numeric_mode=numeric_mode, input_position=True)
                    by_loc[where].append(f"{_prop_key(pname)}{optional}: {param_ts}")

            param_groups = []
            if path_fields:
                param_groups.append("path: { " + "; ".join(path_fields) + " }")
            for loc in ("query", "header", "cookie"):
                if by_loc[loc]:
                    group_req = any(not f.split(":")[0].endswith("?") for f in by_loc[loc])
                    opt_mark = "" if group_req else "?"
                    param_groups.append(f"{loc}{opt_mark}: {{ " + "; ".join(by_loc[loc]) + " }")

            params_ts = "{ " + "; ".join(param_groups) + " }" if param_groups else "Record<string, never>"

            if "requestBody" in op:
                body = op["requestBody"]
                content_entries = []
                for media_type, media_obj in sorted(body.get("content", {}).items()):
                    media_ts = (
                        _ts_type(media_obj["schema"], numeric_mode=numeric_mode, input_position=True)
                        if "schema" in media_obj
                        else "unknown"
                    )
                    content_entries.append(f"{json.dumps(media_type)}: {media_ts}")
                content_ts = "{ " + "; ".join(content_entries) + " }"
                req_ts = content_ts if body.get("required", False) else f"({content_ts}) | undefined"
            else:
                req_ts = "never"

            resp_entries = []
            for status, resp in sorted(op.get("responses", {}).items()):
                content = resp.get("content", {})
                if not content:
                    resp_entries.append(f"{json.dumps(status)}: void")
                else:
                    media_parts = []
                    for media_type, media_obj in sorted(content.items()):
                        media_ts = (
                            _ts_type(media_obj["schema"], numeric_mode=numeric_mode, input_position=False)
                            if "schema" in media_obj
                            else "unknown"
                        )
                        media_parts.append(f"{json.dumps(media_type)}: {media_ts}")
                    resp_entries.append(f"{json.dumps(status)}: {{ content: {{ " + "; ".join(media_parts) + " } }")
            responses_ts = "{ " + "; ".join(resp_entries) + " }"

            lines.append(
                f"  {_prop_key(op_id)}: {{ parameters: {params_ts}; requestBody: {req_ts}; responses: {responses_ts} }};"
            )
            method_lines.append(f"    {method}: Operations[{json.dumps(op_id)}];")

        path_entries.append((path, method_lines))

    lines.extend([
        "}",
        "",
        "export interface Paths {",
    ])
    for path, method_lines in path_entries:
        lines.append(f"  {json.dumps(path)}: {{")
        lines.extend(method_lines)
        lines.append("  };")
    lines.append("}")
    return "\n".join(lines) + "\n"


CONSUMER_HARNESS = """\
import type { Components, Operations, Paths } from './v1';

type SetupOp = Paths['/api/setup']['post'];
const setupReq: SetupOp['requestBody'] = {
  'application/json': {
    email: 'owner@example.test',
    displayName: 'Owner',
    password: 'pw-sample-value',
    setupCode: 'ABCD-EFGH-JKLM',
  },
};
type SetupCreated = SetupOp['responses']['201']['content']['application/json'];
const checkSessionUserId = (s: SetupCreated): string => s.userId;

// Synthesized spaceId path parameter on space-scoped operations even when omitted from OpenAPI parameters[]:
type WatchRunOp = Operations['WatchRun'];
const watchParamsNumeric: WatchRunOp['parameters'] = {
  path: { spaceId: '0196f1a0-0000-7000-8000-000000000001', runId: '0196f1a0-0000-7000-8000-0000000000a1' },
  query: { after: 12 },
};
const watchParamsString: WatchRunOp['parameters'] = {
  path: { spaceId: '0196f1a0-0000-7000-8000-000000000001', runId: '0196f1a0-0000-7000-8000-0000000000a1' },
  query: { after: '12' },
};

// Synthesized spaceId and botId on bot options route where both were omitted in v1.json parameters[]:
type BotLimitsOptionsParams = Paths['/api/spaces/{spaceId}/bots/{botId}/limits/options']['get']['parameters'];
const botLimitsParams: BotLimitsOptionsParams = {
  path: { spaceId: '0196f1a0-0000-7000-8000-000000000001', botId: '0196f1a0-0000-7000-8000-0000000000b1' },
};

// Nullable $ref via oneOf + $ref sibling description, and empty schema JsonElement -> JsonValue:
type MessagePart = Components['schemas']['MessagePartResponse'];
const readPartFile = (part: MessagePart): string | null => (part.file ? part.file.id : null);
type ToolSchema = Components['schemas']['JsonElement'];
const sampleSchema: ToolSchema = { type: 'object', properties: { q: { type: 'string' } } };

// Negative compile-time checks (@ts-expect-error fails tsc if the invalid line unexpectedly compiles):
const invalidWatchMissingSpace: WatchRunOp['parameters'] = {
  // @ts-expect-error spaceId is required on WatchRun path parameters
  path: { runId: '0196f1a0-0000-7000-8000-0000000000a1' },
};
const invalidSetupBody: SetupOp['requestBody'] = {
  // @ts-expect-error setupCode is required in SetupRequest
  'application/json': { email: 'owner@example.test', displayName: 'Owner', password: 'pw' },
};

void [setupReq, checkSessionUserId, watchParamsNumeric, watchParamsString, botLimitsParams, readPartFile, sampleSchema, invalidWatchMissingSpace, invalidSetupBody];
"""


def find_tsc(explicit_path=None):
    if explicit_path is not None:
        resolved = Path(explicit_path)
        return resolved if resolved.exists() else None
    if DEFAULT_TSC.exists():
        return DEFAULT_TSC
    which = shutil.which("tsc")
    return Path(which) if which else None


def verify_typescript_compile(document, tsc_path=None, numeric_mode="wire"):
    """Generate TypeScript declarations from document and typecheck them + a consumer harness with strict tsc."""
    compiler = find_tsc(tsc_path)
    if compiler is None:
        raise RuntimeError(
            f"TypeScript compiler not found at {DEFAULT_TSC}. Run 'npm --prefix client ci --ignore-scripts --no-audit --no-fund'."
        )
    declarations = generate_typescript(document, numeric_mode=numeric_mode)
    with tempfile.TemporaryDirectory(prefix="drover-openapi-ts-") as directory:
        root = Path(directory)
        (root / "v1.d.ts").write_text(declarations, encoding="utf-8")
        (root / "consumer-check.ts").write_text(CONSUMER_HARNESS, encoding="utf-8")
        (root / "tsconfig.json").write_text(
            json.dumps({
                "compilerOptions": {
                    "target": "ES2022",
                    "lib": ["ES2022"],
                    "module": "ESNext",
                    "moduleResolution": "Bundler",
                    "strict": True,
                    "noUncheckedIndexedAccess": True,
                    "exactOptionalPropertyTypes": False,
                    "noEmit": True,
                    "skipLibCheck": False,
                    "types": [],
                },
                "include": ["v1.d.ts", "consumer-check.ts"],
            }),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [str(compiler), "-p", str(root / "tsconfig.json")],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"TypeScript verification failed ({numeric_mode}):\n{proc.stdout}\n{proc.stderr}")
    return declarations


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=SNAPSHOT, help="OpenAPI 3.2.0 contract path")
    parser.add_argument("--output", type=Path, help="Optional path to write generated TypeScript declarations")
    parser.add_argument("--project-31", type=Path, help="Optional path to write lossless OpenAPI 3.1.0 projection")
    parser.add_argument("--numeric-mode", choices=("wire", "literal"), default="wire")
    parser.add_argument("--tsc", type=Path, help="Optional path to tsc executable")
    args = parser.parse_args(argv)

    document = json.loads(args.input.read_text(encoding="utf-8"))
    stats = inspect_dialect(document)
    gaps = audit_gaps(document)
    declarations = verify_typescript_compile(document, tsc_path=args.tsc, numeric_mode=args.numeric_mode)

    if args.output:
        args.output.write_text(declarations, encoding="utf-8")
    if args.project_31:
        projected = project_openapi_31(document)
        args.project_31.write_text(json.dumps(projected, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    print(
        f"Verified OpenAPI {stats['openapi']} contract: {stats['path_count']} paths, "
        f"{stats['operation_count']} operations, {stats['schema_count']} schemas; "
        f"strict TypeScript check passed ({len(gaps['responses_200_without_schema'])} unmodeled 200 bodies documented)."
    )


if __name__ == "__main__":
    main()
