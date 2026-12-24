"""JSON as PostgreSQL can hold it."""

import re

# An escaped NUL or half of a surrogate pair, or what is read past: escaped backslashes, since
# behind one of them the same characters are a text that only spells one, and a whole pair.
_UNSTORABLE = re.compile(
    r"((?:\\\\)+|\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2})"
    r"|\\u(?:0000|[dD][89a-fA-F][0-9a-fA-F]{2})"
)
_SURROGATE = re.compile("[\ud800-\udfff]")


def storable(encoded: str) -> str:
    """Encoded JSON with each character a jsonb value cannot hold made U+FFFD: a NUL, and half of
    a surrogate pair without its other half."""
    if not _encodable(encoded):
        # Halves that meet are one character, as they are when they are escaped.
        encoded = encoded.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
        encoded = _SURROGATE.sub("\ufffd", encoded)
    if "\\u" not in encoded:
        return encoded
    return _UNSTORABLE.sub(lambda found: found[1] or "\\ufffd", encoded)


def _encodable(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True
