"""JSON as PostgreSQL can hold it."""

import re

# How an escape of a NUL or of half of a surrogate pair begins. Most text holds none of them, and
# looking for them is far cheaper than the pattern, which stops at every escape.
_SUSPECT = ("\\u0000", "\\ud", "\\uD")
# An escaped NUL or half of a surrogate pair, or what is read past: escaped backslashes, since
# behind one of them the same characters are a text that only spells one, and a whole pair.
_UNSTORABLE = re.compile(
    r"\\(?:(\\|u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2})"
    r"|u(?:0000|[dD][89a-fA-F][0-9a-fA-F]{2}))"
)
_SURROGATE = re.compile("[\ud800-\udfff]")


def storable(encoded: str) -> str:
    """Encoded JSON with each character a jsonb value cannot hold made U+FFFD: a NUL, and half of
    a surrogate pair without its other half."""
    if not _encodable(encoded):
        # Halves that meet are one character, as they are when they are escaped.
        encoded = encoded.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
        encoded = _SURROGATE.sub("\ufffd", encoded)
    if not any(mark in encoded for mark in _SUSPECT):
        return encoded
    return _UNSTORABLE.sub(lambda found: found[0] if found[1] else "\\ufffd", encoded)


def _encodable(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True
