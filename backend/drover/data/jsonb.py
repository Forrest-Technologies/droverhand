"""JSON as PostgreSQL can hold it."""

import re

# An escaped NUL. Behind an odd backslash the same characters are a text that spells one.
_NUL = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


def storable(encoded: str) -> str:
    """Encoded JSON with each NUL character, which a jsonb value cannot hold, made U+FFFD."""
    return _NUL.sub(r"\1\\ufffd", encoded) if "\\u0000" in encoded else encoded
