"""Find email addresses in untrusted text in time proportional to its length.

The addresses are those of ``\\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}\\b``, case ignored. Run as one
pattern, every word boundary of a long run without an ``@`` starts a scan to the end of that run:
40,000 characters of ``a.a.a.`` held the event loop for seconds. Here each ``@`` that a domain
follows is found first, and only the characters before it are read back to where the name begins.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_DOMAIN = re.compile(r"(?i)@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_NAME = re.compile(r"(?i)[A-Z0-9._%+-]*")
_EDGE = re.compile(r"\b")


def _addresses(text: str) -> Iterator[tuple[int, int]]:
    free = 0
    for domain in _DOMAIN.finditer(text):
        at = domain.start()
        # A name holds no "@", so what is read back never goes past the one before.
        before = text[max(free, text.rfind("@", free, at) + 1) : at]
        name = _NAME.match(before[::-1])
        edge = _EDGE.search(text, at - (name.end() if name else 0), at)
        if edge is None or edge.start() == at:
            continue
        free = domain.end()
        yield edge.start(), free


class EmailAddresses:
    """Answers ``search`` and ``sub`` as the compiled pattern would."""

    def search(self, text: str) -> bool:
        return next(_addresses(text), None) is not None

    def sub(self, replacement: str, text: str) -> str:
        parts: list[str] = []
        end = 0
        for start, stop in _addresses(text):
            parts += (text[end:start], replacement)
            end = stop
        return "".join((*parts, text[end:]))
