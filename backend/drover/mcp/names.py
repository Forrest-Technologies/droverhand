"""Keep model-visible names stable when a connection adds colliding tools."""

from collections.abc import Iterable
from hashlib import sha256
from uuid import UUID


def names(entries: Iterable[tuple[UUID, str, str]]) -> dict[UUID, str]:
    taken: set[str] = set()
    result = {}
    for key, slug, raw in entries:
        # The old runtime replaced each non-ASCII UTF-16 code unit.
        clean = "".join(
            ch
            if ch.isascii() and (ch.isalnum() or ch in "-_")
            else "__"
            if ord(ch) > 65535
            else "_"
            for ch in raw
        )
        base = f"{slug}__{clean}"
        value = base[:64]
        if value in taken:
            digest = sha256(raw.encode()).hexdigest()
            length = 6
            index = 0
            while value in taken:
                if length < 64:
                    suffix = digest[:length]
                    length += 4
                else:
                    suffix = f"{digest[:10]}{index:x}"
                    index += 1
                value = base[: 63 - len(suffix)] + "_" + suffix
        taken.add(value)
        result[key] = value
    return result
