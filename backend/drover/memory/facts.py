"""What every memory service is handed and hands back, whichever one it is."""

import hashlib
from collections.abc import Iterable
from uuid import UUID

from drover.memory.service import flatten, quoted


def person_in_space(space: UUID, person: UUID) -> str:
    """One person in one space as a memory service knows them: an id that names neither."""
    digest = hashlib.sha256(space.bytes + person.bytes).digest()
    # The original adapter constructs a Guid from a little-endian byte array.
    return UUID(bytes_le=digest[:16]).hex


def bounded(facts: Iterable[str], maximum: int) -> str:
    """Each distinct fact as one quoted line, those that fit, and a count of those that do not."""
    lines = [f"- {quoted(fact)}" for fact in dict.fromkeys(map(flatten, facts)) if fact]
    whole = "\n".join(lines)
    if len(whole) <= maximum:
        return whole
    room = maximum - len(_left_out(len(lines))) - 2
    kept: list[str] = []
    for line in lines:
        cost = len(line) + (1 if kept else 0)
        if cost <= room:
            kept.append(line)
            room -= cost
    notice = _left_out(len(lines) - len(kept))
    if not kept:
        return notice if len(notice) <= maximum else ""
    return "\n".join(kept) + "\n\n" + notice


def _left_out(count: int) -> str:
    return f"{count} recalled {'fact' if count == 1 else 'facts'} did not fit."
