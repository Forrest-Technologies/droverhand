"""Validate individual browser actions before approval and dispatch."""

from collections.abc import Mapping
from urllib.parse import urlsplit

from drover.agents.arguments import problem
from drover.catalog import builtins
from drover.connectors.clipboard_text import looks_secret

_SCHEMA = next(tool.inputSchema for tool in builtins() if tool.name == "local.browser")


def _placed(mark: Mapping[str, object]) -> bool:
    """Whether a mark has one place. The add-on checks it again against the page."""
    numbers = [mark[key] for key in ("x", "y", "toX", "toY") if key in mark]
    if any(type(value) is not int or value > 2_147_483_647 for value in numbers):
        return False
    if ("x" in mark) != ("y" in mark) or ("toX" in mark) != ("toY" in mark):
        return False
    element = mark.get("element")
    if ("x" in mark) == (element is not None):
        return False
    if isinstance(element, str) and not 0 < len(element) <= 256:
        return False
    if "toX" in mark and ("x" not in mark or mark.get("shape") not in ("circle", "box")):
        return False
    return mark.get("shape") != "label" or "text" in mark


def valid_command(args: Mapping[str, object]) -> bool:
    if any(value is None for value in args.values()) or problem(_SCHEMA, args):
        return False
    action = args.get("action")
    if action not in ("tabs", "open") and "tab" not in args:
        return False
    for key in ("tab", "x", "y", "toX", "toY", "offset", "amount"):
        if key in args:
            value = args[key]
            if type(value) is not int or value > 2_147_483_647:
                return False
    element, text, find = args.get("element"), args.get("text"), args.get("find")
    if isinstance(element, str) and (not element or len(element) > 256 or "x" in args):
        return False
    if isinstance(find, str) and len(find) > 512:
        return False
    if "question" in args and action != "screenshot":
        return False
    if ("x" in args) != ("y" in args):
        return False
    if "text" in args and action not in ("type", "select"):
        return False
    if ("marks" in args or "seconds" in args) and action != "show":
        return False
    target = element is not None or "x" in args
    match action:
        case "open" | "navigate":
            url = args.get("url")
            if not isinstance(url, str) or len(url) > 8192 or not url.isprintable():
                return False
            try:
                address = urlsplit(url)
                return (
                    address.scheme in ("http", "https")
                    and bool(address.hostname)
                    and address.username is None
                    and address.port != 0
                )
            except ValueError:
                return False
        case "handoff":
            return (
                isinstance(find, str)
                and bool(find.strip())
                and not target
                and "keys" not in args
                and "url" not in args
            )
        case "show":
            marks = args.get("marks")
            return isinstance(marks, list) and not target and all(_placed(mark) for mark in marks)
        case "click" | "doubleClick" | "move":
            return target
        case "drag":
            return target and "toX" in args and "toY" in args
        case "type" | "select":
            return (
                element is not None
                and isinstance(text, str)
                and 0 < len(text) <= (512 if action == "select" else 16384)
                and not looks_secret(text)
            )
        case "key":
            keys = args.get("keys")
            return (
                isinstance(keys, list)
                and 0 < len(keys) <= 8
                and all(0 < len(k) <= 32 for k in keys)
            )
        case "scroll":
            amount = args.get("amount", 1)
            return "direction" in args and isinstance(amount, int) and amount <= 10000
    return True
