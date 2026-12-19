"""Remove revealed values and recognizable provider credentials before publication.

A seatbelt, not a guarantee: a secret returned in another form (encoded, split) is not
caught. Output that streams in pieces is held back with ``shown_until``, so a shape split
between two pieces is redacted whole. The primary control is that secrets do not enter tool arguments at all.

The shapes are the reference server's ``Redactor.TokenShapes``, matched with the same result
as its one alternation: the leftmost match wins, and at one position the earlier shape. That
alternation is not run as one pattern here. Two of its shapes make a backtracking matcher
read the rest of the text again from every place they could start, so a tool result of a few
hundred kilobytes that repeats ``eyJ`` or a key's first line held the event loop for minutes.
The reference bounds a match at two seconds; this reads the text once instead.
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import overload

MARK = "[redacted]"
_SHORTEST_SECRET = 8

# Provider keys, GitHub and Slack tokens and AWS access key ids. Each reads forward only: a
# place it cannot match costs no more than the run of characters it read.
_PLAIN = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
)
# A bearer header's value. The reference looks behind for the word; reading the word as part
# of the pattern lets the search skip to it, and the group is what is replaced.
_BEARER = re.compile(r"[Bb]earer ([A-Za-z0-9._~+/-]{20,}=*)")
_BEARER_WORD = len("Bearer ")
_BEARER_START = re.compile(r"[Bb]earer ")
# A JSON web token, and the run of characters its first part is made of.
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
_JWT_RUN = re.compile(r"[A-Za-z0-9_-]*")
# A PEM private key, from its first line to the first last line after it.
_PEM_FIRST = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_LAST = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
# Text with none of these has no shape in it, which is nearly all text.
_HINT = re.compile(r"sk-|gh[pousr]_|github_pat_|xox[abprs]-|AKIA|eyJ|earer |-----BEGIN ")
_NOWHERE = (-1, -1)

SHAPE_HOLD_LIMIT = 8192
"""The most text ``open_shape`` keeps back for one unfinished shape: room for a 4096-bit PEM key
(about 3.3 KB) or a long web token. Past it the text is let go, redacted as it stands."""
_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def _table(characters: str) -> bytes:
    """A byte table that keeps 1 for each of the characters and 0 for every other byte."""
    return bytes(1 if chr(byte) in characters else 0 for byte in range(256))


# Every character a token's run goes on with. Each is ASCII, so the run of them a text ends with
# is as long in UTF-8 as in characters: it is found with a byte table, which is many times
# faster than str.rstrip with a set of characters.
_RUN = frozenset(_ALNUM + "._~+/-=_")
_RUN_TABLE = _table("".join(_RUN))
# Each shape that ends where its run of characters ends: what to find, the place the shape
# starts from it, what confirms it there, its length, and its run's characters. A start is open
# while its run reaches the end of the text.
_OPEN_TOKENS = (
    ("sk-", 0, None, 3, _table(_ALNUM + "_-")),
    ("gh", 0, re.compile(r"gh[pousr]_"), 4, _table(_ALNUM)),
    ("github_pat_", 0, None, 11, _table(_ALNUM + "_")),
    ("xox", 0, re.compile(r"xox[abprs]-"), 5, _table(_ALNUM + "-")),
    ("AKIA", 0, None, 4, _table(_ALNUM[:26] + _ALNUM[52:])),
    ("eyJ", 0, None, 3, _table(_ALNUM + "_-.")),
    ("earer ", 1, re.compile(r"[Bb]earer "), 7, _RUN_TABLE),
)
# Beginnings of what starts a shape, whole ones too (a bearer word ends in a space, outside any
# run). A text that ends in one may be starting a shape.
_STARTS = (
    "sk-",
    *(f"gh{kind}_" for kind in "pousr"),
    "github_pat_",
    *(f"xox{kind}-" for kind in "abprs"),
    "AKIA",
    "eyJ",
    "Bearer ",
    "bearer ",
    "-----BEGIN ",
)
_BEGINNINGS = frozenset(start[:size] for start in _STARTS for size in range(1, len(start) + 1))
_FIRSTS = frozenset(start[0] for start in _STARTS)
_LONGEST_BEGINNING = max(len(start) for start in _STARTS)
_PEM_HEADER_SO_FAR = re.compile(r"-----BEGIN [A-Z ]*-{0,4}")
# How many times shown_until moves its place back to keep a shape whole.
_MOVES = 4


class Secrets(Sequence[str]):
    """The exact values one run removes wherever they show (RunSession.Redactor's secrets).

    Shared by everything that redacts for the run, so a value handed to the run after it
    started, such as a renewed sign-in token, is removed from then on (Redactor.Remember). Kept
    longest first, so a value inside another is not cut out of it first. Its repr names no value.
    """

    __slots__ = ("_values",)

    def __init__(self, values: Iterable[str | None] = ()) -> None:
        self._values = _ordered(values)

    def remember(self, value: str | None) -> None:
        """Removes ``value`` from everything redacted from now on. A short value is ignored."""
        if value and len(value) >= _SHORTEST_SECRET and value not in self._values:
            # One tuple swapped whole: a reader on another task sees the old or the new one.
            self._values = _ordered((*self._values, value))

    @property
    def values(self) -> tuple[str, ...]:
        """The values, longest first. A new tuple each time one is remembered, so a reader that
        keeps what it was built from can tell by identity, at no cost, that nothing changed."""
        return self._values

    @overload
    def __getitem__(self, index: int) -> str: ...
    @overload
    def __getitem__(self, index: slice) -> Sequence[str]: ...
    def __getitem__(self, index: int | slice) -> str | Sequence[str]:
        return self._values[index]

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Secrets({len(self._values)} values)"


def _ordered(secrets: Iterable[str | None]) -> tuple[str, ...]:
    if isinstance(secrets, Secrets):
        return secrets._values
    return tuple(
        sorted({s for s in secrets if s and len(s) >= _SHORTEST_SECRET}, key=len, reverse=True)
    )


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """The text without the revealed values and without anything shaped like a credential."""
    return _redact(text, _ordered(secrets))


def _redact(text: str, ordered: tuple[str, ...]) -> str:
    for value in ordered:
        text = text.replace(value, MARK)
    return _shapes(text) if _HINT.search(text) else text


def open_shape(text: str) -> int:
    """Where a shape the text's next piece could still complete starts, or ``len(text)``.

    Text before that place can be redacted and shown now: no shape in it can grow. Only the
    last ``SHAPE_HOLD_LIMIT`` characters are looked at, so a shape still open past that is let
    go. A token is looked for only in the run of token characters the text ends with, and a
    key only when a key's first line is there: text that ends in a line break costs one find.
    """
    size = len(text)
    floor = max(0, size - SHAPE_HOLD_LIMIT)
    start = size
    if size and text[-1] in _RUN:
        window = text[floor:].encode()
        # Every open token starts in the run of token characters the text ends with, or (a
        # bearer value) one word before it.
        low = max(floor, size - _run_back(window, _RUN_TABLE) - _BEARER_WORD)
        for find, back, confirm, length, table in _OPEN_TOKENS:
            at = text.find(find, low)
            if at < 0:
                continue
            # Its own run at the end: a start is open when what follows it lies in that run.
            own = size - _run_back(window, table) - length + back
            at = text.find(find, max(at, own, back))
            while 0 <= at < start:
                if confirm is None or confirm.match(text, at - back):
                    start = at - back
                    break
                at = text.find(find, at + 1)
    # A text that ends in the beginning of what starts a shape.
    for length in range(min(_LONGEST_BEGINNING, size - floor), 0, -1):
        if text[size - length] in _FIRSTS and text[size - length :] in _BEGINNINGS:
            start = min(start, size - length)
            break
    if text.find("-----BEGIN ", floor) >= 0:
        start = min(start, _open_key(text, floor))
    return start


def _run_back(raw: bytes, table: bytes) -> int:
    """How many bytes at the end of ``raw`` are in the table's run."""
    return len(raw) - 1 - raw.translate(table).rfind(0)


def _run_on(raw: bytes, table: bytes) -> int:
    """How many bytes at the start of ``raw`` are in the table's run."""
    at = raw.translate(table).find(0)
    return len(raw) if at < 0 else at


def shown_until(text: str, hold: int = 0) -> int:
    """How much of the text can be redacted and shown now, keeping at least ``hold`` characters
    back: up to where a shape the next piece could complete starts (``open_shape``), and never
    through the middle of a shape, so each part shown is redacted whole."""
    size = len(text)
    cut = min(size - min(hold, size), open_shape(text))
    # Moving back to the start of one shape can cut another that runs into it; a few moves
    # settle it, as each one goes back.
    for _ in range(_MOVES):
        if cut in (0, size) or (moved := _whole_before(text, cut)) == cut:
            break
        cut = moved
    return cut


def _whole_before(text: str, cut: int) -> int:
    """``cut``, or the start of the shape it would cut in two."""
    floor = max(0, cut - SHAPE_HOLD_LIMIT)
    start = cut
    # A token that runs through the place: it lies in the run of token characters around it,
    # with a bearer value's word before that run.
    if text[cut - 1] in _RUN and text[cut] in _RUN:
        low = max(floor, cut - _run_back(text[floor:cut].encode(), _RUN_TABLE) - _BEARER_WORD)
        part = text[low : cut + _run_on(text[cut : cut + SHAPE_HOLD_LIMIT].encode(), _RUN_TABLE)]
        if _HINT.search(part):
            for begins, ends in _spans(part):
                if low + begins >= cut:
                    break
                if low + ends > cut:
                    # A bearer value is shown with its word, so the word is held with it.
                    start = low + begins
                    if _BEARER_START.match(text, start - _BEARER_WORD, start):
                        start -= _BEARER_WORD
                    break
    # A bearer value's word that the place cuts.
    word = text.find("earer ", max(floor, cut - _BEARER_WORD), cut + _BEARER_WORD)
    if word > floor and word <= cut and _BEARER.match(text, word - 1):
        start = min(start, word - 1)
    # A private key that runs through the place.
    first = text.rfind("-----BEGIN ", floor, cut)
    if first >= 0 and (header := _PEM_FIRST.match(text, first)) is not None:
        last = _PEM_LAST.search(text, header.end())
        if last is not None and last.end() > cut:
            start = min(start, first)
    return start


def redact_json(value: object, secrets: Iterable[str | None] = ()) -> object:
    """The same JSON with every string in it, keys included, redacted.

    Keys are assigned, not added: two keys can redact to the same text, and the last one
    wins, as it does for most readers of JSON.
    """
    # Ordered once for the whole value, not once for each string in it.
    known = _ordered(secrets)

    def walk(item: object) -> object:
        if isinstance(item, str):
            return _redact(item, known)
        if isinstance(item, Mapping):
            return {_redact(str(key), known): walk(inner) for key, inner in item.items()}
        if isinstance(item, list | tuple):
            return [walk(inner) for inner in item]
        return item

    return walk(value)


# Rust candidate: this is a single forward scan over text that can be a megabyte of tool
# output on the run's hot path. A Rust regex set (linear by construction) over the bytes
# would do all eight shapes in one pass without the bookkeeping below.
def _shapes(text: str) -> str:
    kept: list[str] = []
    copied = 0
    for start, end in _spans(text):
        kept.append(text[copied:start])
        kept.append(MARK)
        copied = end
    kept.append(text[copied:])
    return "".join(kept)


def _spans(text: str, position: int = 0) -> Iterator[tuple[int, int]]:
    """Each shape from ``position`` on, leftmost first, as the reference's alternation finds them."""
    size = len(text)
    dead = position
    plain: tuple[int, int] | None = _NOWHERE
    bearer: tuple[int, int] | None = _NOWHERE
    key: tuple[int, int] | None = _NOWHERE
    last = _NOWHERE
    while position < size:
        # The next of each shape, found again only once it is behind the place reached.
        if plain is not None and plain[0] < position:
            found = _PLAIN.search(text, position)
            plain = found.span() if found else None
        if bearer is not None and bearer[0] < position:
            # The word may lie in what was just replaced: only its value has to come after.
            found = _BEARER.search(text, max(0, position - _BEARER_WORD))
            bearer = found.span(1) if found else None
        if key is not None and key[0] < position:
            key, last = _key(text, position, last)
        # A web token is looked for only up to the nearest of those, so one that is found is
        # the leftmost match of all and is never read twice. It comes before a bearer value
        # that starts at the same place, as it does in the reference's alternation. Where one
        # cannot start, nothing later in the same run of its characters can either: ``dead``
        # skips them.
        bound = min(
            plain[0] if plain else size,
            bearer[0] + 1 if bearer else size,
            key[0] if key else size,
        )
        token = None
        at = text.find("eyJ", max(position, dead), min(size, bound + 2))
        while at >= 0:
            matched = _JWT.match(text, at)
            if matched:
                token = matched.span()
                break
            run = _JWT_RUN.match(text, at)
            dead = run.end() if run else at + 3
            at = text.find("eyJ", dead, min(size, bound + 2))
        if token is None:
            # The leftmost of the rest, and at one place the earlier shape of the reference.
            candidates = [found for found in (plain, bearer, key) if found is not None]
            if not candidates:
                break
            token = min(candidates, key=lambda found: found[0])
        yield token
        position = token[1]


def _key(
    text: str, position: int, last: tuple[int, int]
) -> tuple[tuple[int, int] | None, tuple[int, int]]:
    """The first private key at or after ``position``, and the last line that ended it.

    A last line already found is used again while a first line still comes before it, and
    once none is left no first line is looked for again: the text is read once for them.
    """
    first = _PEM_FIRST.search(text, position)
    if first is None:
        return None, last
    if last[0] < first.end():
        found = _PEM_LAST.search(text, first.end())
        if found is None:
            return None, last
        last = found.span()
    return (first.start(), last[1]), last


def _open_key(text: str, floor: int) -> int:
    """Where a private key with no last line yet starts, or a key's first line still being
    written; ``len(text)`` if neither. Keys are paired first line to the next last line, as
    ``_key`` pairs them."""
    position = floor
    while (first := _PEM_FIRST.search(text, position)) is not None:
        last = _PEM_LAST.search(text, first.end())
        if last is None:
            return first.start()
        position = last.end()
    header = text.rfind("-----BEGIN ", floor)
    if _PEM_HEADER_SO_FAR.fullmatch(text, header):
        return header
    return len(text)
