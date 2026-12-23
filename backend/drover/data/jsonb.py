"""JSON as PostgreSQL can hold it."""

import re

# An escaped NUL, or escaped backslashes. Those are read past, since behind one of them the same
# characters are a text that only spells a NUL.
_NUL = re.compile(r"((?:\\\\)+)|\\u0000")


def storable(encoded: str) -> str:
    """Encoded JSON with each NUL character, which a jsonb value cannot hold, made U+FFFD."""
    if "\\u0000" not in encoded:
        return encoded
    return _NUL.sub(lambda found: found[1] or "\\ufffd", encoded)
