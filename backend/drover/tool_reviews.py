"""The definition of a tool as a person last accepted it, kept while a changed one waits for review."""

from __future__ import annotations

import json


def accepted_definition(stored: object) -> dict[str, object] | None:
    """Read a stored snapshot. The .NET server wrote the same fields as Title, Description, ..."""
    if isinstance(stored, str):
        stored = json.loads(stored)
    if not isinstance(stored, dict):
        return None
    return {f"{key[:1].lower()}{key[1:]}": value for key, value in stored.items()}
