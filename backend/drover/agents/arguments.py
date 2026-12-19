"""Check a tool call's arguments against the tool's JSON Schema, in words a model can act on.

Port of ToolArgumentSchema.cs. It covers what tool servers put in their schemas: ``type``,
``enum``, ``const``, ``properties``, ``required``, ``additionalProperties``, ``items``,
``prefixItems``, the length, size and range bounds, ``pattern``, ``allOf``, ``anyOf``,
``oneOf``, ``not`` and local ``$ref``s. A keyword it does not know, such as ``format``, never
refuses a call: the tool server still checks it, as for a direct call.
"""

import json
import math
from collections.abc import Mapping
from urllib.parse import unquote

import regex

_MAX_DEPTH = 32
_PATTERN_SECONDS = 0.05


def problem(schema: object, value: object) -> str | None:
    """The first problem with ``value`` against ``schema``, or None when it fits."""
    return _check(schema, schema, value, "arguments", 0)


def _check(root: object, schema: object, value: object, path: str, depth: int) -> str | None:
    if depth > _MAX_DEPTH or schema is True or schema is None:
        return None
    if schema is False:
        return f"{path} is not allowed."
    if not isinstance(schema, Mapping):
        return None
    reference = schema.get("$ref")
    if isinstance(reference, str) and (target := _resolve(root, reference)) is not None:
        found = _check(root, target, value, path, depth + 1)
        if found is not None:
            return found
    found = (
        _type_problem(schema, value, path)
        or _value_problem(schema, value, path)
        or _combined_problem(root, schema, value, path, depth)
    )
    if found is not None:
        return found
    if isinstance(value, Mapping):
        return _object_problem(root, schema, value, path, depth)
    if isinstance(value, list):
        return _array_problem(root, schema, value, path, depth)
    if isinstance(value, str):
        return _string_problem(schema, value, path)
    if _is_number(value):
        return _number_problem(schema, float(value), path)  # type: ignore[arg-type]
    return None


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is(kind: str, value: object) -> bool:
    match kind:
        case "object":
            return isinstance(value, Mapping)
        case "array":
            return isinstance(value, list)
        case "string":
            return isinstance(value, str)
        case "number":
            return _is_number(value)
        case "integer":
            return (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and float(value).is_integer()
            )
        case "boolean":
            return isinstance(value, bool)
        case "null":
            return value is None
    return True


def _type_problem(schema: Mapping[str, object], value: object, path: str) -> str | None:
    kind = schema.get("type")
    allowed = (
        [kind]
        if isinstance(kind, str)
        else [k for k in kind if isinstance(k, str)]
        if isinstance(kind, list)
        else []
    )
    if not allowed or any(_is(name, value) for name in allowed):
        return None
    return (
        f"{path} must be {' or '.join(_article(name) for name in allowed)}, not {_describe(value)}."
    )


def _same(left: object, right: object) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def _raw(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _value_problem(schema: Mapping[str, object], value: object, path: str) -> str | None:
    if "const" in schema and not _same(schema["const"], value):
        return f"{path} must be {_raw(schema['const'])}."
    choices = schema.get("enum")
    if isinstance(choices, list) and not any(_same(choice, value) for choice in choices):
        return f"{path} must be one of {', '.join(_raw(choice) for choice in choices[:20])}."
    return None


def _combined_problem(
    root: object, schema: Mapping[str, object], value: object, path: str, depth: int
) -> str | None:
    every = schema.get("allOf")
    if isinstance(every, list):
        for part in every:
            found = _check(root, part, value, path, depth + 1)
            if found is not None:
                return found
    # oneOf is checked as anyOf: a call that fits two branches is still a call the server can read.
    for keyword in ("anyOf", "oneOf"):
        branches = schema.get(keyword)
        if isinstance(branches, list) and branches:
            problems = [_check(root, part, value, path, depth + 1) for part in branches]
            if all(p is not None for p in problems):
                return problems[0]
    if "not" in schema and _check(root, schema["not"], value, path, depth + 1) is None:
        return f"{path} has a value the tool does not allow."
    return None


def _object_problem(
    root: object, schema: Mapping[str, object], value: Mapping[str, object], path: str, depth: int
) -> str | None:
    declared = schema.get("properties")
    properties = declared if isinstance(declared, Mapping) else None
    needed = schema.get("required")
    required = [n for n in needed if isinstance(n, str)] if isinstance(needed, list) else []
    for name in required:
        if name not in value:
            return f"{path} needs {name}."
    additional = schema.get("additionalProperties")
    for name, item in value.items():
        inner = f"{path}.{name}"
        if properties is not None and name in properties:
            # A model often sends null for an optional argument it means to leave out.
            if item is None and name not in required:
                continue
            found = _check(root, properties[name], item, inner, depth + 1)
            if found is not None:
                return found
        elif additional is False:
            names = ", ".join(properties) if properties else "no arguments"
            return f"{path} has no {name}. It takes {names}."
        elif isinstance(additional, Mapping):
            found = _check(root, additional, item, inner, depth + 1)
            if found is not None:
                return found
    count = len(value)
    least = _bound(schema, "minProperties")
    if least is not None and count < least:
        return f"{path} needs at least {least} properties."
    most = _bound(schema, "maxProperties")
    if most is not None and count > most:
        return f"{path} takes at most {most} properties."
    return None


def _array_problem(
    root: object, schema: Mapping[str, object], value: list[object], path: str, depth: int
) -> str | None:
    least = _bound(schema, "minItems")
    if least is not None and len(value) < least:
        return f"{path} needs at least {least} items."
    most = _bound(schema, "maxItems")
    if most is not None and len(value) > most:
        return f"{path} takes at most {most} items."
    prefix = schema.get("prefixItems")
    prefix_items = prefix if isinstance(prefix, list) else []
    items = schema.get("items")
    for index, item in enumerate(value):
        item_schema = prefix_items[index] if index < len(prefix_items) else items
        if item_schema is not None:
            found = _check(root, item_schema, item, f"{path}[{index}]", depth + 1)
            if found is not None:
                return found
    if schema.get("uniqueItems") is True:
        for first in range(len(value)):
            for second in range(first + 1, len(value)):
                if _same(value[first], value[second]):
                    return f"{path} has the same item twice, at {first} and {second}."
    return None


def _string_problem(schema: Mapping[str, object], text: str, path: str) -> str | None:
    length = len(text)
    least = _bound(schema, "minLength")
    if least is not None and length < least:
        return f"{path} needs at least {least} characters."
    most = _bound(schema, "maxLength")
    if most is not None and length > most:
        return f"{path} takes at most {most} characters."
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and _matches(pattern, text) is False:
        return f"{path} must match the pattern {pattern}."
    return None


def _matches(pattern: str, text: str) -> bool | None:
    """Whether the text matches, or None when the pattern cannot be read or runs too long."""
    try:
        return regex.search(pattern, text, timeout=_PATTERN_SECONDS) is not None
    except (regex.error, TimeoutError):
        return None


def _format(number: float) -> str:
    return str(int(number)) if number.is_integer() else repr(number)


def _number_problem(schema: Mapping[str, object], number: float, path: str) -> str | None:
    minimum = _number(schema, "minimum")
    if minimum is not None and number < minimum:
        return f"{path} must be at least {_format(minimum)}."
    maximum = _number(schema, "maximum")
    if maximum is not None and number > maximum:
        return f"{path} must be at most {_format(maximum)}."
    above = _number(schema, "exclusiveMinimum")
    if above is not None and number <= above:
        return f"{path} must be more than {_format(above)}."
    below = _number(schema, "exclusiveMaximum")
    if below is not None and number >= below:
        return f"{path} must be less than {_format(below)}."
    step = _number(schema, "multipleOf")
    if step is not None and step > 0 and abs(math.remainder(number, step)) > 1e-9:
        return f"{path} must be a multiple of {_format(step)}."
    return None


def _bound(schema: Mapping[str, object], keyword: str) -> int | None:
    found = schema.get(keyword)
    if isinstance(found, bool) or not _is_number(found):
        return None
    number = float(found)  # type: ignore[arg-type]
    return int(number) if number.is_integer() and abs(number) < 2**31 else None


def _number(schema: Mapping[str, object], keyword: str) -> float | None:
    found = schema.get(keyword)
    return float(found) if _is_number(found) else None  # type: ignore[arg-type]


def _resolve(root: object, reference: str) -> object | None:
    """A local reference such as ``#/$defs/address``. Anything else is left to the server."""
    if not reference.startswith("#"):
        return None
    current = root
    for part in (p for p in reference[1:].split("/") if p):
        name = unquote(part).replace("~1", "/").replace("~0", "~")
        if not isinstance(current, Mapping) or name not in current:
            return None
        current = current[name]
    return current


def _article(kind: str) -> str:
    if kind in {"object", "array", "integer"}:
        return f"an {kind}"
    return "null" if kind == "null" else f"a {kind}"


def _describe(value: object) -> str:
    if isinstance(value, Mapping):
        return "an object"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, bool):
        return "a boolean"
    if _is_number(value):
        return "a number"
    return "null"
