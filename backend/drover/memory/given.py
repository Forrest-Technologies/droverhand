"""Which of a bot's notes a run is given. A run and the person's own list of notes both ask here,
so what the person is told is what the bot gets."""

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from drover.accounts.preferences import units


@dataclass(frozen=True, slots=True)
class Note:
    id: UUID
    text: str
    changed: float


def given(notes: Iterable[Note], allowance: int) -> frozenset[UUID]:
    """The most recently changed notes that fit, up to the first that does not."""
    kept: set[UUID] = set()
    room = allowance
    for note in sorted(notes, key=lambda note: (-note.changed, note.id)):
        length = units(note.text)
        if length > room:
            break
        kept.add(note.id)
        room -= length
    return frozenset(kept)
